"""Классификация ошибок записи, quarantine и retry пачек (DEBT-CAT-06, T4).

Обработка отката при записи пачек транзакций сканера (план §3.4):

- **Transient** — временные сбои БД (deadlock, serialization failure,
  lock timeout, кратковременный обрыв соединения). Пачка повторяется
  с exponential backoff; при исчерпании попыток — skip + quarantine.
- **Persistent** — постоянные ошибки (IntegrityError: FK/unique,
  ошибки нормализации данных). Retry бессмысленен — сразу skip + quarantine.
- **Fatal** — БД недоступна, ошибка конфигурации, permission denied.
  Скан прерывается (``ScanFatalError``), запись в quarantine неattempt-ится.
- **Crash** — процесс убит (OOM kill, segfault, deploy). БД откатывает
  незакоммиченную пачку автоматически; перезапуск → re-scan идемпотентен
  (``BookWriter.exists`` находит закоммиченные книги). Явной обработки
  не требует — см. docstring модуля.

Quarantine: список сбойных записей (файл + причина + классификация)
копится в ``ScanBatcher.quarantine`` и выгружается в лог вызывающим
кодом (``opdsScanner.write_quarantine_log``).
"""

import logging
import time
from dataclasses import dataclass

from django.db import Error, IntegrityError

#: Число попыток записи пачки при transient-ошибках (включая первую).
SCAN_TX_BATCH_MAX_ATTEMPTS = 3
#: Базовая пауза exponential backoff между попытками (секунды).
SCAN_TX_BATCH_RETRY_BASE_DELAY = 1.0


class ScanFatalError(Exception):
    """Фатальная ошибка скана: БД недоступна, конфиг, permission denied.

    Скан прерывается: вызывающий код (management-команда) должен
    обработать исключение и завершить работу с ненулевым кодом.
    """


@dataclass(frozen=True)
class QuarantineEntry:
    """Запись quarantine-списка: файл + причина + классификация."""

    path: str
    reason: str
    kind: str


def is_transient_error(err: BaseException) -> bool:
    """Временный сбой БД: deadlock, serialization failure, lock timeout.

    К ним относится кратковременный обрыв соединения (OperationalError),
    если он не является фатальным (access denied / unavailable).
    """
    from django.db.utils import InterfaceError, OperationalError

    if isinstance(err, (InterfaceError, OperationalError)):
        text = str(err).lower()
        # Явно фатальные варианты обрыва — не retry.
        if "access denied" in text or "unavailable" in text:
            return False
        return True
    return False


def is_fatal_error(err: BaseException) -> bool:
    """Фатальная ошибка: БД недоступна, конфиг, permission denied."""
    from django.db.utils import InterfaceError, OperationalError

    if isinstance(err, (InterfaceError, OperationalError)):
        text = str(err).lower()
        return "access denied" in text or "unavailable" in text
    return False


def classify_error(err: BaseException) -> str:
    """Классификация ошибки записи: ``transient`` / ``persistent`` / ``fatal``.

    - ``IntegrityError`` (FK/unique) и прочие ошибки данных → ``persistent``;
    - deadlock/serialization/lock timeout/обрыв соединения → ``transient``;
    - БД недоступна (access denied/unavailable), ошибка конфигурации,
      permission denied → ``fatal``.
    """
    if is_fatal_error(err):
        return "fatal"
    if isinstance(err, IntegrityError):
        return "persistent"
    if is_transient_error(err):
        return "transient"
    if isinstance(err, Error):
        # Прочие ошибки БД (DataError, ProgrammingError и т.п.) — постоянные.
        return "persistent"
    return "persistent"


def write_batch_with_retry(
    write_batch,
    *,
    logger: logging.Logger,
    max_attempts: int = SCAN_TX_BATCH_MAX_ATTEMPTS,
    base_delay: float = SCAN_TX_BATCH_RETRY_BASE_DELAY,
):
    """Выполняет ``write_batch()`` с retry для transient-ошибок пачки.

    ``write_batch()`` должен бросать исключение при неуспешной записи
    (внутри своей транзакции). Retry: до ``max_attempts`` попыток,
    exponential backoff (``base_delay * 2 ** (attempt - 1)``).
    Persistent и fatal — без retry: fatal поднимается как ``ScanFatalError``,
    persistent — как есть (вызывающий код quarantines запись).

    Возвращает результат ``write_batch()`` при успехе.
    """
    attempt = 0
    while True:
        try:
            return write_batch()
        except Exception as err:  # noqa: BLE001 — классификация по типу
            attempt += 1
            kind = classify_error(err)
            if kind == "fatal":
                raise ScanFatalError(str(err)) from err
            if kind == "transient" and attempt < max_attempts:
                delay = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "ScanBatcher: transient-ошибка пачки (попытка %d/%d): %s; "
                    "повтор через %.1fс",
                    attempt,
                    max_attempts,
                    err,
                    delay,
                )
                time.sleep(delay)
                continue
            # Лимит попыток исчерпан либо ошибка постоянная/не классифицирована.
            raise


def write_batch_quarantined(write_batch, err: Exception, path: str, logger):
    """Записывает запись в quarantine после исчерпания retry."""
    entry = QuarantineEntry(
        path=path,
        reason=str(err),
        kind=classify_error(err),
    )
    logger.warning(
        "ScanBatcher: запись %s quarantined (%s): %s",
        path,
        entry.kind,
        entry.reason,
    )
    return entry
