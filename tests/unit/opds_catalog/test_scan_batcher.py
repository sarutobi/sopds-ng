"""Юнит-тесты ScanBatcher (DEBT-CAT-06, T1).

Проверяют буферизацию, коммит пачки одной транзакцией, финальный flush,
счётчики записей и приведение конфига ``SCAN_TX_BATCH_SIZE``.
"""

import logging
from types import SimpleNamespace

import pytest
from constance import config as constance_config
from django.db import connection, transaction

from book_tools.dto import Author, BookMetadata
from opds_catalog.config import catalog_config
from opds_catalog.constants import CAT_NORMAL
from opds_catalog.models import Book, Catalog
from opds_catalog.services import scan_batcher as scan_batcher_module
from opds_catalog.services.book_writer import (
    BookWriter,
    FileSpec,
    PreparedBook,
    WriteOutcome,
)
from opds_catalog.services.scan_batcher import (
    SCAN_TX_BATCH_SIZE_DEFAULT,
    SCAN_TX_BATCH_SIZE_MAX,
    SCAN_TX_BATCH_SIZE_MIN,
    ScanBatcher,
    resolve_batch_size,
)


class RecordingWriter:
    """Фейковый writer: записывает вызовы, не обращается к БД.

    Реализует контракт BookWriter T2: ``prepare`` (фаза 1, autocommit)
    и ``write`` (фаза 2, внутри atomic пачки).
    """

    def __init__(self, fail_filenames=()):
        self.calls = []
        self.prepare_calls = []
        self.fail_filenames = set(fail_filenames)

    def prepare(self, meta):
        """Фаза 1: резолв справочников (autocommit, вне atomic)."""
        self.prepare_calls.append(
            {
                "meta": meta,
                "in_atomic": connection.in_atomic_block,
            }
        )
        return PreparedBook(authors=[], genres=[], series=[])

    def write(self, prepared, *, meta, file, catalog, cat_type):
        """Фаза 2: запись книги (внутри atomic пачки)."""
        self.calls.append(
            {
                "meta": meta,
                "prepared": prepared,
                "file": file,
                "catalog": catalog,
                "cat_type": cat_type,
                "in_atomic": connection.in_atomic_block,
            }
        )
        if file.filename in self.fail_filenames:
            raise RuntimeError(f"boom: {file.filename}")
        return WriteOutcome(
            book=None,
            created=True,
            authors_linked=0,
            genres_linked=0,
            series_linked=0,
        )

    def save_book(self, meta, *, file, catalog, cat_type):
        """Legacy-совместимость: prepare + write."""
        prepared = self.prepare(meta)
        return self.write(
            prepared,
            meta=meta,
            file=file,
            catalog=catalog,
            cat_type=cat_type,
        )


def make_file(filename):
    return FileSpec(
        path=f"/books/{filename}",
        filename=filename,
        rel_path=f"books/{filename}",
        extension=".fb2",
        file_size=1024,
    )


def add_book(batcher, filename, title=None):
    return batcher.add(
        BookMetadata(title=title or filename),
        file=make_file(filename),
        catalog=SimpleNamespace(),
        cat_type=CAT_NORMAL,
    )


@pytest.fixture
def logger():
    return logging.getLogger("test.scan_batcher")


@pytest.mark.django_db(transaction=True)
class TestScanBatcherBuffering:
    def test_add_buffers_without_writing(self, logger):
        writer = RecordingWriter()
        batcher = ScanBatcher(writer, batch_size=3, logger=logger)

        assert add_book(batcher, "a.fb2") == []
        assert add_book(batcher, "b.fb2") == []

        assert writer.calls == []
        assert batcher.pending_count == 2
        assert batcher.flushed_count == 0
        assert batcher.total_added == 2

    def test_batch_commit_is_one_transaction(self, logger, monkeypatch):
        writer = RecordingWriter()
        batcher = ScanBatcher(writer, batch_size=3, logger=logger)

        real_atomic = transaction.atomic
        atomic_entries = []

        def counting_atomic(*args, **kwargs):
            ctx = real_atomic(*args, **kwargs)

            class _Counting:
                def __enter__(self):
                    atomic_entries.append(1)
                    return ctx.__enter__()

                def __exit__(self, *exc):
                    return ctx.__exit__(*exc)

            return _Counting()

        monkeypatch.setattr(
            scan_batcher_module,
            "transaction",
            SimpleNamespace(atomic=counting_atomic),
        )

        add_book(batcher, "a.fb2")
        add_book(batcher, "b.fb2")
        assert writer.calls == []
        # Фаза 1 (prepare) в add — вне atomic; atomic не открывался.
        assert atomic_entries == []

        results = add_book(batcher, "c.fb2")

        assert len(results) == 3
        assert all(r.error is None and r.outcome is not None for r in results)
        assert len(writer.calls) == 3
        assert all(call["in_atomic"] for call in writer.calls)
        # T2: 1 atomic пачки + 3 savepoint (по книге) = 4 входа.
        assert len(atomic_entries) == 4
        assert not connection.in_atomic_block
        assert batcher.pending_count == 0
        assert batcher.flushed_count == 3
        assert batcher.total_added == 3

    def test_final_flush_writes_remainder(self, logger):
        writer = RecordingWriter()
        batcher = ScanBatcher(writer, batch_size=10, logger=logger)

        add_book(batcher, "a.fb2")
        add_book(batcher, "b.fb2")
        assert writer.calls == []

        results = batcher.flush()

        assert len(results) == 2
        assert len(writer.calls) == 2
        assert batcher.pending_count == 0
        assert batcher.flushed_count == 2

        # Повторный flush пустого буфера — no-op.
        assert batcher.flush() == []
        assert len(writer.calls) == 2

    def test_flush_empty_does_not_open_atomic(self, logger, monkeypatch):
        batcher = ScanBatcher(RecordingWriter(), batch_size=5, logger=logger)

        real_atomic = transaction.atomic
        atomic_entries = []

        def counting_atomic(*args, **kwargs):
            ctx = real_atomic(*args, **kwargs)

            class _Counting:
                def __enter__(self):
                    atomic_entries.append(1)
                    return ctx.__enter__()

                def __exit__(self, *exc):
                    return ctx.__exit__(*exc)

            return _Counting()

        monkeypatch.setattr(
            scan_batcher_module,
            "transaction",
            SimpleNamespace(atomic=counting_atomic),
        )

        assert batcher.flush() == []
        assert atomic_entries == []

    def test_counters_across_batches(self, logger):
        writer = RecordingWriter()
        batcher = ScanBatcher(writer, batch_size=2, logger=logger)

        for name in ("a.fb2", "b.fb2", "c.fb2", "d.fb2", "e.fb2"):
            add_book(batcher, name)

        assert batcher.flushed_count == 4
        assert batcher.pending_count == 1
        assert batcher.total_added == 5

        batcher.flush()
        assert batcher.flushed_count == 5
        assert batcher.pending_count == 0
        assert batcher.total_added == 5

    def test_batch_rollback_only_failed_book(self, logger):
        """T2: битая книга откатывается к savepoint, пачка продолжает.

        Семантика T2: при ошибке записи одной книги она откатывается
        к своему savepoint, остальные книги пачки коммитятся.
        """
        writer = RecordingWriter(fail_filenames={"b.fb2"})
        batcher = ScanBatcher(writer, batch_size=3, logger=logger)

        add_book(batcher, "a.fb2")
        add_book(batcher, "b.fb2")
        results = add_book(batcher, "c.fb2")

        assert len(results) == 3
        # a.fb2 и c.fb2 — успешны, b.fb2 — ошибка (savepoint rollback).
        assert results[0].error is None and results[0].outcome is not None
        assert results[1].outcome is None and results[1].error is not None
        assert results[2].error is None and results[2].outcome is not None
        assert batcher.pending_count == 0
        # Счётчик успешных записей — только успешные книги.
        assert batcher.flushed_count == 2

        # Батчер пригоден для следующей пачки после savepoint-отката.
        assert add_book(batcher, "d.fb2") == []
        assert batcher.pending_count == 1

    def test_context_manager_flushes_on_exit(self, logger):
        writer = RecordingWriter()
        with ScanBatcher(writer, batch_size=10, logger=logger) as batcher:
            add_book(batcher, "a.fb2")
            assert batcher.pending_count == 1

        assert batcher.pending_count == 0
        assert len(writer.calls) == 1

    def test_invalid_explicit_batch_size(self, logger):
        writer = RecordingWriter()
        with pytest.raises(ValueError):
            ScanBatcher(writer, batch_size=0, logger=logger)
        with pytest.raises(ValueError):
            ScanBatcher(writer, batch_size="3", logger=logger)


class TestResolveBatchSize:
    @pytest.mark.parametrize(
        "value,expected",
        [
            (2000, 2000),
            (1000, SCAN_TX_BATCH_SIZE_MIN),
            (5000, SCAN_TX_BATCH_SIZE_MAX),
            (999, SCAN_TX_BATCH_SIZE_MIN),
            (5001, SCAN_TX_BATCH_SIZE_MAX),
            (0, SCAN_TX_BATCH_SIZE_DEFAULT),
            (-5, SCAN_TX_BATCH_SIZE_DEFAULT),
            (None, SCAN_TX_BATCH_SIZE_DEFAULT),
            ("2000", SCAN_TX_BATCH_SIZE_DEFAULT),
            (True, SCAN_TX_BATCH_SIZE_DEFAULT),
            (3.5, SCAN_TX_BATCH_SIZE_DEFAULT),
        ],
    )
    def test_resolve_batch_size(self, value, expected):
        assert resolve_batch_size(value) == expected


@pytest.mark.django_db(transaction=True)
class TestScanBatcherConfig:
    def test_default_batch_size_from_config(self, logger):
        batcher = ScanBatcher(RecordingWriter(), logger=logger)
        assert batcher.batch_size == SCAN_TX_BATCH_SIZE_DEFAULT
        assert catalog_config.SCAN_TX_BATCH_SIZE == SCAN_TX_BATCH_SIZE_DEFAULT

    def test_config_value_is_clamped(self, logger):
        constance_config.SOPDS_SCAN_TX_BATCH_SIZE = 999
        assert catalog_config.SCAN_TX_BATCH_SIZE == 999
        assert (
            ScanBatcher(RecordingWriter(), logger=logger).batch_size
            == SCAN_TX_BATCH_SIZE_MIN
        )

        constance_config.SOPDS_SCAN_TX_BATCH_SIZE = 9000
        assert (
            ScanBatcher(RecordingWriter(), logger=logger).batch_size
            == SCAN_TX_BATCH_SIZE_MAX
        )


@pytest.mark.django_db(transaction=True)
class TestScanBatcherRealWriter:
    def test_real_writer_writes_books_in_batches(self, logger):
        catalog = Catalog.objects.create(
            cat_name="books", path="books", cat_type=CAT_NORMAL
        )
        writer = BookWriter(logger=logger)
        batcher = ScanBatcher(writer, batch_size=2, logger=logger)

        for index in range(3):
            batcher.add(
                BookMetadata(
                    title=f"Book {index}",
                    authors=[
                        Author(
                            first_name="Иван",
                            last_name="Петров",
                            full_name="Иван Петров",
                        )
                    ],
                ),
                file=make_file(f"book{index}.fb2"),
                catalog=catalog,
                cat_type=CAT_NORMAL,
            )

        # Первая пачка (2 книги) уже скоммичена, третья — в буфере.
        assert Book.objects.count() == 2
        assert batcher.pending_count == 1

        batcher.flush()
        assert Book.objects.count() == 3
        assert batcher.flushed_count == 3
