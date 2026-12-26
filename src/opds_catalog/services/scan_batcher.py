"""Батчинг транзакций сканера (DEBT-CAT-06, T1+T2+T4).

``ScanBatcher`` буферизует записи книг пачки и записывает их через
``BookWriter.prepare`` (фаза 1, autocommit) и ``BookWriter.write``
(фаза 2, одна ``transaction.atomic()`` на пачку + savepoint по книге):
каждая пачка — своя транзакция. Завершённые пачки переживают крах скана
посреди обхода, а блокировки БД держатся только на уровне пачки.

Двухфазная запись (T2): фаза 1 — резолв справочников пачки в AUTO COMMIT
(каждый ``create`` коммитится сразу; упавший create в кэш не попадает →
кэш валиден всегда, evict не нужен); фаза 2 — запись книг+связей пачкой
в одной ``transaction.atomic()`` с savepoint-изоляцией на каждую книгу:
битая книга откатывается к savepoint, пачка продолжает с остальными.

Обработка отката (T4): ошибки записи пачки классифицируются
(``scan_errors.classify_error``):
- **transient** (deadlock, serialization failure, lock timeout,
  кратковременный обрыв БД) — retry пачки с exponential backoff;
  при исчерпании попыток — skip + quarantine;
- **persistent** (IntegrityError FK/unique, ошибки данных) — сразу
  skip + quarantine (retry бессмысленен);
- **fatal** (БД недоступна, config error, permission denied) — abort
  скана: пачка пробрасывается как ``ScanFatalError``;
- **crash** (OOM kill, segfault) — БД откатывает незакоммиченную пачку
  автоматически; перезапуск → re-scan идемпотентен (exists находит
  закоммиченные книги), явной обработки не требует.

Quarantine-список сбойных записей (файл + причина + классификация)
копится в ``ScanBatcher.quarantine``; вызывающий код (opdsScanner)
собирает его в общий список и выгружает в лог.
"""

import logging
import time
from dataclasses import dataclass, field

from django.db import transaction

from book_tools.dto import BookMetadata
from opds_catalog.models import Catalog
from opds_catalog.services.book_writer import (
    BookWriter,
    FileSpec,
    PreparedBook,
    WriteOutcome,
)
from opds_catalog.services.scan_errors import (
    QuarantineEntry,
    ScanFatalError,
    classify_error,
)

#: Значение по умолчанию для размера пачки транзакций скана.
SCAN_TX_BATCH_SIZE_DEFAULT = 2000
#: Допустимый минимум размера пачки (конфиг ``SCAN_TX_BATCH_SIZE``).
SCAN_TX_BATCH_SIZE_MIN = 1000
#: Допустимый максимум размера пачки (конфиг ``SCAN_TX_BATCH_SIZE``).
SCAN_TX_BATCH_SIZE_MAX = 5000


def resolve_batch_size(value: object) -> int:
    """Приводит значение конфига ``SCAN_TX_BATCH_SIZE`` к допустимому размеру.

    Правила (зафиксированы для T1):
    - не-``int`` (включая ``bool``, ``None``, строки) или значение ``<= 0``
      → значение по умолчанию (2000);
    - ``int`` ниже минимума → минимум (1000);
    - ``int`` выше максимума → максимум (5000);
    - в диапазоне → без изменений.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return SCAN_TX_BATCH_SIZE_DEFAULT
    return max(SCAN_TX_BATCH_SIZE_MIN, min(SCAN_TX_BATCH_SIZE_MAX, value))


@dataclass(frozen=True)
class BufferedBook:
    """Запись книги, ожидающая записи в БД (один элемент буфера пачки).

    При добавлении в буфер (``add``) выполняется фаза 1 — резолв
    справочников (``BookWriter.prepare``) в AUTO COMMIT; результат
    сохраняется в ``prepared`` и используется фазой 2 (``write``).
    """

    meta: BookMetadata
    file: FileSpec
    catalog: Catalog
    cat_type: int
    prepared: PreparedBook | None = field(default=None, repr=False)


@dataclass(frozen=True)
class FlushResult:
    """Результат записи одной записи буфера при flush пачки.

    При успешной записи ``outcome`` заполнен, ``error`` — ``None``.
    При откате пачки ``outcome`` — ``None``, ``error`` — исключение,
    вызвавшее откат (вся пачка откатывается целиком, см. модуль).
    """

    pending: BufferedBook
    outcome: WriteOutcome | None
    error: Exception | None


class ScanBatcher:
    """Буфер пачки записей скана с записью пачки в одной транзакции.

    API для потока скана:
    - ``add(...)`` — добавить книгу в буфер; при достижении размера пачки
      автоматически выполняется ``flush()``;
    - ``flush()`` — записать накопленный буфер одной пачкой и вернуть
      результаты записи по каждой записи буфера;
    - ``pending_count`` / ``flushed_count`` / ``total_added`` — счётчики записей;
    - ``quarantine`` — список сбойных записей (файл + причина + классификация).

    Явный ``batch_size`` (``>= 1``) используется как есть, без clamp —
    это позволяет юнит-тестам использовать малые пачки. Когда ``batch_size``
    не задан, размер берётся из ``catalog_config.SCAN_TX_BATCH_SIZE`` и
    приводится через :func:`resolve_batch_size` (диапазон 1000–5000).

    T4: transient-ошибки пачки повторяются с exponential backoff
    (``max_attempts``/``retry_base_delay``); persistent — сразу в
    quarantine; fatal — ``ScanFatalError`` (abort скана).
    """

    def __init__(
        self,
        writer: BookWriter,
        batch_size: int | None = None,
        logger: logging.Logger | None = None,
        max_attempts: int = 3,
        retry_base_delay: float = 1.0,
    ) -> None:
        self._writer = writer
        if batch_size is None:
            # Ленивый импорт: config тянет constance, а ScanBatcher может
            # импортироваться в тестах без инициализации constance.
            from opds_catalog.config import catalog_config

            batch_size = resolve_batch_size(catalog_config.SCAN_TX_BATCH_SIZE)
        if (
            isinstance(batch_size, bool)
            or not isinstance(batch_size, int)
            or batch_size < 1
        ):
            raise ValueError(
                f"batch_size должен быть int >= 1, получено: {batch_size!r}"
            )
        self._batch_size = batch_size
        self._logger = logger or logging.getLogger(__name__)
        self._buffer: list[BufferedBook] = []
        self._flushed_count = 0
        self._total_added = 0
        self._max_attempts = max_attempts
        self._retry_base_delay = retry_base_delay
        self._quarantine: list[QuarantineEntry] = []

    @property
    def batch_size(self) -> int:
        """Размер пачки (количество записей до авто-flush)."""
        return self._batch_size

    @property
    def pending_count(self) -> int:
        """Количество записей, накопленных в буфере и ещё не записанных."""
        return len(self._buffer)

    @property
    def flushed_count(self) -> int:
        """Количество успешно записанных записей за все flush пачек."""
        return self._flushed_count

    @property
    def total_added(self) -> int:
        """Общее количество записей, добавленных через :meth:`add`."""
        return self._total_added

    @property
    def quarantine(self) -> list[QuarantineEntry]:
        """Сбойные записи пачек (файл + причина + классификация).

        Пополняется при skip+quarantine: persistent-ошибки и transient-ошибки
        с исчерпанием retry. Не очищается автоматически — вызывающий код
        (opdsScanner) выгружает список в лог и может очистить его сам.
        """
        return self._quarantine

    def drain_quarantine(self) -> list[QuarantineEntry]:
        """Возвращает quarantine-список и очищает его (однократность учёта).

        T4-fix: метод для переноса quarantine-записей в bad_books вызывающего
        кода. Возвращает список записей и очищает внутренний ``_quarantine``,
        чтобы повторные flush() не дублировали записи.
        """
        entries = self._quarantine
        self._quarantine = []
        return entries

    def add(
        self,
        meta: BookMetadata,
        *,
        file: FileSpec,
        catalog: Catalog,
        cat_type: int,
    ) -> list[FlushResult]:
        """Добавляет книгу в буфер пачки.

        Фаза 1 (T2): резолв справочников (``BookWriter.prepare``) выполняется
        СРАЗУ при добавлении — в AUTO COMMIT (вне ``transaction.atomic()``).
        Каждый ``create`` справочника коммитится немедленно; упавший create
        в кэш ``BookWriter`` не попадает → кэш валиден всегда, evict не нужен.

        Если буфер достиг размера пачки, выполняется flush и возвращаются
        результаты записи пачки; иначе возвращается пустой список.
        """
        # Фаза 1: резолв справочников в AUTO COMMIT (вне atomic).
        # Ошибка резолва — исключение на уровне вызывающего кода скана
        # (классификация transient/persistent — T4).
        prepared = self._writer.prepare(meta)
        self._buffer.append(
            BufferedBook(
                meta=meta,
                file=file,
                catalog=catalog,
                cat_type=cat_type,
                prepared=prepared,
            )
        )
        self._total_added += 1
        if len(self._buffer) >= self._batch_size:
            return self.flush()
        return []

    def flush(self) -> list[FlushResult]:
        """Записывает буфер пачки двумя фазами и очищает буфер.

        Пустой буфер — no-op (транзакция не открывается).

        Фаза 1 (резолв справочников, ``prepare``) выполнена в ``add`` в
        AUTO COMMIT — кэш ``BookWriter`` валиден всегда, evict не нужен.

        Фаза 2: книги+связи пачки пишутся в одной ``transaction.atomic()``
        с savepoint-изоляцией на каждую книгу (вложенный ``atomic``):
        битая книга откатывается к savepoint, пачка продолжает с остальными
        (1 битая ≠ потеря пачки). Успешные книги пачки коммитятся вместе.

        T4: ошибка ВНЕ savepoint (падение пачки) классифицируется:
        transient — retry пачки с exponential backoff (до ``max_attempts``
        попыток); persistent — сразу skip+quarantine; fatal — abort скана
        (``ScanFatalError``). При исчерпании retry пачки — skip+quarantine.
        """
        if not self._buffer:
            return []
        pending = self._buffer
        self._buffer = []
        results: list[FlushResult] = []
        written = 0
        attempt = 0
        last_err: Exception | None = None
        while True:
            attempt += 1
            last_err = None  # noqa: F841 — используется в finally для логирования
            try:
                with transaction.atomic():
                    for item in pending:
                        # Savepoint-изоляция на каждую книгу: битая книга
                        # откатывается к savepoint, пачка продолжает.
                        try:
                            with transaction.atomic():
                                outcome = self._writer.write(
                                    item.prepared,
                                    meta=item.meta,
                                    file=item.file,
                                    catalog=item.catalog,
                                    cat_type=item.cat_type,
                                )
                        except Exception as book_err:
                            # Transient-ошибка на уровне книги: retry пачки.
                            # Persistent/fatal — savepoint откатил книгу,
                            # пачка продолжает с остальными.
                            kind = classify_error(book_err)
                            if kind == "fatal":
                                # Fatal: abort скана.
                                raise
                            elif kind == "transient":
                                # Transient: поднимаем наверх для retry пачки.
                                raise
                            # Persistent в savepoint: книга откатана,
                            # пачка продолжает.
                            self._logger.warning(
                                f"ScanBatcher: книга "
                                f"{item.file.rel_path}/{item.file.filename} "
                                f"откатана к savepoint ({kind}): {book_err}"
                            )
                            # T4: persistent/fatal в savepoint — книга в quarantine.
                            self._quarantine.append(
                                QuarantineEntry(
                                    path=f"{item.file.rel_path}/{item.file.filename}",
                                    reason=str(book_err),
                                    kind=kind,
                                )
                            )
                            results.append(
                                FlushResult(pending=item, outcome=None, error=book_err)
                            )
                            continue
                        results.append(
                            FlushResult(pending=item, outcome=outcome, error=None)
                        )
                        written += 1
                break  # Пачка записана — выходим из цикла retry.
            except Exception as err:
                # Падение ВНЕ savepoint (например, недоступна БД при входе
                # в atomic пачки): откатывается вся пачка. Классификация T4.
                kind = classify_error(err)
                if kind == "fatal":
                    # Fatal: abort скана — исключение наверх.
                    self._logger.error(
                        f"ScanBatcher: фатальная ошибка пачки из "
                        f"{len(pending)} записей: {err}"
                    )
                    raise ScanFatalError(str(err)) from err
                if kind == "transient" and attempt < self._max_attempts:
                    # Transient: retry пачки с exponential backoff.
                    delay = self._retry_base_delay * (2 ** (attempt - 1))
                    self._logger.warning(
                        f"ScanBatcher: transient-ошибка пачки из "
                        f"{len(pending)} записей (попытка {attempt}/"
                        f"{self._max_attempts}): {err}; повтор через "
                        f"{delay:.1f}с"
                    )
                    _sleep(delay)
                    # При повторе результаты предыдущей попытки сбрасываются:
                    # пачка пишется целиком заново.
                    results = []
                    written = 0
                    continue
                # Лимит попыток исчерпан либо ошибка постоянная:
                # skip + quarantine всей пачки.
                self._logger.error(
                    f"ScanBatcher: откат пачки из {len(pending)} записей "
                    f"({kind}): {err}"
                )
                for item in pending:
                    self._quarantine.append(
                        QuarantineEntry(
                            path=f"{item.file.rel_path}/{item.file.filename}",
                            reason=str(err),
                            kind=kind,
                        )
                    )
                    results.append(FlushResult(pending=item, outcome=None, error=err))
                break
        self._flushed_count += written
        return results

    def __enter__(self) -> "ScanBatcher":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # Финальный flush остатка буфера при выходе из контекста.
        self.flush()


def _sleep(seconds: float) -> None:
    """Пауза между попытками retry (вынесено для monkeypatch в тестах)."""
    time.sleep(seconds)
