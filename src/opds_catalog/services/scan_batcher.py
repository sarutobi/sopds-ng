"""Батчинг транзакций сканера (DEBT-CAT-06, T1).

``ScanBatcher`` буферизует записи книг пачки и записывает их через
``BookWriter.save_book`` одной пачкой внутри отдельной ``transaction.atomic()``:
каждая пачка — своя транзакция. Завершённые пачки переживают крах скана
посреди обхода, а блокировки БД держатся только на уровне пачки.

Двухфазная запись (резолв справочников в autocommit + savepoint по книге)
и классификация откатов — отдельные задачи T2/T4 и в этот модуль НЕ входят:
при ошибке внутри пачки откатывается вся пачка (записи будут переобработаны
при следующем скане — запись идемпотентна по ``(path, filename)``).
"""

import logging
from dataclasses import dataclass

from django.db import transaction

from book_tools.dto import BookMetadata
from opds_catalog.models import Catalog
from opds_catalog.services.book_writer import BookWriter, FileSpec, WriteOutcome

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
    """Запись книги, ожидающая записи в БД (один элемент буфера пачки)."""

    meta: BookMetadata
    file: FileSpec
    catalog: Catalog
    cat_type: int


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
    - ``pending_count`` / ``flushed_count`` / ``total_added`` — счётчики записей.

    Явный ``batch_size`` (``>= 1``) используется как есть, без clamp —
    это позволяет юнит-тестам использовать малые пачки. Когда ``batch_size``
    не задан, размер берётся из ``catalog_config.SCAN_TX_BATCH_SIZE`` и
    приводится через :func:`resolve_batch_size` (диапазон 1000–5000).
    """

    def __init__(
        self,
        writer: BookWriter,
        batch_size: int | None = None,
        logger: logging.Logger | None = None,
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

    def add(
        self,
        meta: BookMetadata,
        *,
        file: FileSpec,
        catalog: Catalog,
        cat_type: int,
    ) -> list[FlushResult]:
        """Добавляет книгу в буфер пачки.

        Если буфер достиг размера пачки, выполняется flush и возвращаются
        результаты записи пачки; иначе возвращается пустой список.
        """
        self._buffer.append(
            BufferedBook(meta=meta, file=file, catalog=catalog, cat_type=cat_type)
        )
        self._total_added += 1
        if len(self._buffer) >= self._batch_size:
            return self.flush()
        return []

    def flush(self) -> list[FlushResult]:
        """Записывает буфер пачки одной транзакцией и очищает буфер.

        Пустой буфер — no-op (транзакция не открывается). При исключении
        внутри пачки вся пачка откатывается, буфер очищается, а в
        результатах каждой записи пачки указывается ошибка; скан может
        продолжаться с новой пачки.
        """
        if not self._buffer:
            return []
        pending = self._buffer
        self._buffer = []
        results: list[FlushResult] = []
        try:
            with transaction.atomic():
                for item in pending:
                    outcome = self._writer.save_book(
                        item.meta,
                        file=item.file,
                        catalog=item.catalog,
                        cat_type=item.cat_type,
                    )
                    results.append(
                        FlushResult(pending=item, outcome=outcome, error=None)
                    )
        except Exception as err:
            self._logger.error(
                f"ScanBatcher: откат пачки из {len(pending)} записей: {err}"
            )
            return [
                FlushResult(pending=item, outcome=None, error=err) for item in pending
            ]
        self._flushed_count += len(results)
        return results

    def __enter__(self) -> "ScanBatcher":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # Финальный flush остатка буфера при выходе из контекста.
        self.flush()
