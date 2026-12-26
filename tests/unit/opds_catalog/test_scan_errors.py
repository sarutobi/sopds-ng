"""Юнит-тесты обработки отката записи пачек (DEBT-CAT-06, T4).

Проверяют классификацию ошибок (transient/persistent/fatal), retry с
exponential backoff для transient-ошибок, quarantine для persistent и
transient с исчерпанием retry, abort для fatal.
"""

from unittest.mock import Mock, patch

import pytest
from django.db import DataError, IntegrityError, OperationalError, transaction

from opds_catalog.services.book_writer import FileSpec, PreparedBook
from opds_catalog.services.scan_batcher import ScanBatcher
from opds_catalog.services.scan_errors import (
    QuarantineEntry,
    ScanFatalError,
    classify_error,
    is_fatal_error,
    is_transient_error,
)


def make_writer(write_exception=None):
    """Фейковый BookWriter, возвращающий PreparedBook и выбрасывающий write_exception."""

    def write_side_effect(*args, **kwargs):
        if write_exception:
            raise write_exception
        return Mock()

    writer = Mock()
    writer.prepare.return_value = PreparedBook([], [], [])
    writer.write.side_effect = write_side_effect
    return writer


def make_catalog():
    """Фейковый Catalog для тестов."""
    return Mock()


def make_filespec(name="book1.fb2"):
    """Файл-спецификация для тестов."""
    return FileSpec(
        path="lib",
        filename=name,
        rel_path="lib",
        extension="fb2",
        file_size=1024,
    )


def _nullcontext():
    """Контекстный менеджер-заглушка для transaction.atomic() в unit-тестах."""
    from contextlib import nullcontext

    return nullcontext()


class TestClassifyError:
    """Тесты классификации ошибок."""

    def test_transient_deadlock(self):
        """deadlock detected → transient."""
        err = OperationalError("deadlock detected")
        assert classify_error(err) == "transient"
        assert is_transient_error(err)

    def test_transient_serialization_failure(self):
        """serialization failure → transient."""
        err = OperationalError("serialization failure")
        assert classify_error(err) == "transient"

    def test_transient_lock_timeout(self):
        """lock timeout → transient."""
        err = OperationalError("lock timeout")
        assert classify_error(err) == "transient"

    def test_transient_connection_broken(self):
        """кратковременный обрыв соединения → transient."""
        err = OperationalError("connection broken")
        assert classify_error(err) == "transient"

    def test_persistent_integrity_error(self):
        """IntegrityError → persistent."""
        err = IntegrityError("UNIQUE constraint failed: book.path")
        assert classify_error(err) == "persistent"
        assert not is_transient_error(err)

    def test_persistent_data_error(self):
        """DataError → persistent."""
        err = DataError("string data, right truncation")
        assert classify_error(err) == "persistent"

    def test_fatal_access_denied(self):
        """access denied → fatal."""
        err = OperationalError("access denied for user")
        assert classify_error(err) == "fatal"
        assert is_fatal_error(err)

    def test_fatal_unavailable(self):
        """unavailable → fatal."""
        err = OperationalError("database unavailable")
        assert classify_error(err) == "fatal"
        assert is_fatal_error(err)

    def test_unknown_error_persistent(self):
        """неизвестная ошибка → persistent (безопасный дефолт)."""
        err = ValueError("unknown")
        assert classify_error(err) == "persistent"


class TestScanBatcherRetry:
    """Тесты retry для transient-ошибок."""

    def test_transient_retry_success(self, monkeypatch):
        """Transient → retry → success (после 1-2 неудачных попыток)."""
        # Пачка из 2 книг; write падает с OperationalError 2 раза, потом успех.
        # Каждая книга имеет свой счётчик вызовов.
        call_counts = {"b1.fb2": 0, "b2.fb2": 0}

        def write_side_effect(
            prepared, meta=None, file=None, catalog=None, cat_type=None
        ):
            filename = file.filename if file else "unknown"
            call_counts[filename] += 1
            print(
                f"write_side_effect called for {filename}, call #{call_counts[filename]}"
            )
            # Каждая книга падает 1 раз (transient), потом успех.
            if call_counts[filename] == 1:
                print(f"  → raising OperationalError for {filename}")
                raise OperationalError("deadlock detected")
            print(f"  → returning Mock() for {filename}")
            return Mock()

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        # monkeypatch _sleep, чтобы не ждать реального backoff.
        sleeps = []

        def fake_sleep(seconds):
            sleeps.append(seconds)

        monkeypatch.setattr("opds_catalog.services.scan_batcher._sleep", fake_sleep)

        # Mock transaction.atomic() — unit-тесты не требуют реальной БД.
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(writer, batch_size=2, logger=Mock())
        # Первый add: буфер < batch_size, flush не вызывается.
        batcher.add(
            Mock(), file=make_filespec("b1.fb2"), catalog=make_catalog(), cat_type=0
        )
        # Второй add: буфер == batch_size, flush вызывается автоматически.
        result2 = batcher.add(
            Mock(), file=make_filespec("b2.fb2"), catalog=make_catalog(), cat_type=0
        )

        # Flush был вызван автоматически при втором add: 2 результата.
        assert len(result2) == 2
        # Печатаем результаты для отладки.
        for i, r in enumerate(result2):
            print(f"result2[{i}]: error={r.error}, outcome={r.outcome}")
        print(f"call_counts: {call_counts}")
        print(f"sleeps: {sleeps}")
        assert all(r.error is None for r in result2)
        assert all(r.outcome is not None for r in result2)
        # Retry пачки: attempt 1 падает на b1, attempt 2 падает на b2,
        # attempt 3 — успех. 2 retry с backoff 1s, 2s.
        assert sleeps == [1.0, 2.0]
        # Quarantine пуст — пачка в итоге успешна.
        assert batcher.quarantine == []
        assert batcher.flushed_count == 2

    def test_transient_retry_exhausted_quarantine(self, monkeypatch):
        """Transient → retry → fail → quarantine (после исчерпания попыток)."""

        def write_side_effect(*args, **kwargs):
            raise OperationalError("connection reset by peer")

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        sleeps = []
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher._sleep",
            lambda s: sleeps.append(s),
        )
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(
            writer, batch_size=2, logger=Mock(), max_attempts=3, retry_base_delay=1.0
        )
        # Первый add: буфер < batch_size.
        batcher.add(
            Mock(), file=make_filespec("b1.fb2"), catalog=make_catalog(), cat_type=0
        )
        # Второй add: буфер == batch_size, flush вызывается автоматически.
        result2 = batcher.add(
            Mock(), file=make_filespec("b2.fb2"), catalog=make_catalog(), cat_type=0
        )

        # Flush был вызван автоматически: 2 результата с ошибками.
        assert len(result2) == 2
        assert all(r.error is not None for r in result2)
        assert all(r.outcome is None for r in result2)
        # 2 retry (3 попытки всего): backoff 1s, 2s.
        assert sleeps == [1.0, 2.0]
        # Quarantine: 2 записи с классификацией transient.
        assert len(batcher.quarantine) == 2
        assert all(isinstance(e, QuarantineEntry) for e in batcher.quarantine)
        assert all(e.kind == "transient" for e in batcher.quarantine)
        assert batcher.flushed_count == 0

    def test_persistent_no_retry_quarantine(self, monkeypatch):
        """Persistent → skip+quarantine (retry не вызывается)."""

        def write_side_effect(*args, **kwargs):
            raise IntegrityError("UNIQUE constraint failed: book.path")

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        sleeps = []
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher._sleep",
            lambda s: sleeps.append(s),
        )
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(writer, batch_size=1, logger=Mock(), max_attempts=3)
        # batch_size=1: flush вызывается при первом add.
        results = batcher.add(
            Mock(), file=make_filespec("b1.fb2"), catalog=make_catalog(), cat_type=0
        )

        # Пачка в quarantine сразу, без retry.
        assert len(results) == 1
        assert results[0].error is not None
        assert sleeps == []  # retry не вызывался
        assert len(batcher.quarantine) == 1
        assert batcher.quarantine[0].kind == "persistent"
        assert batcher.flushed_count == 0

    def test_fatal_abort_raises(self, monkeypatch):
        """Fatal → abort (ScanFatalError)."""

        def write_side_effect(*args, **kwargs):
            raise OperationalError("access denied for user")

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        monkeypatch.setattr("opds_catalog.services.scan_batcher._sleep", lambda s: None)
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(writer, batch_size=1, logger=Mock(), max_attempts=3)
        # batch_size=1: flush вызывается при первом add.
        with pytest.raises(ScanFatalError):
            batcher.add(
                Mock(), file=make_filespec("b1.fb2"), catalog=make_catalog(), cat_type=0
            )

    def test_quarantine_list_contains_all_entries(self, monkeypatch):
        """Quarantine-список содержит все сбойные записи с причинами."""
        # 3 книги; write падает для каждой с своей ошибкой.
        errors = [
            IntegrityError("UNIQUE constraint failed: book.path"),
            DataError("string data, right truncation"),
            ValueError("unknown error"),
        ]
        call_idx = {"n": 0}

        def write_side_effect(*args, **kwargs):
            idx = call_idx["n"]
            call_idx["n"] += 1
            raise errors[idx]

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        monkeypatch.setattr("opds_catalog.services.scan_batcher._sleep", lambda s: None)
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(writer, batch_size=3, logger=Mock(), max_attempts=1)
        # batch_size=3: flush вызывается при третьем add.
        results = []
        for i in range(3):
            r = batcher.add(
                Mock(),
                file=make_filespec(f"b{i}.fb2"),
                catalog=make_catalog(),
                cat_type=0,
            )
            if len(r) == 3:  # Flush был вызван при третьем add.
                results = r

        # Все 3 записи в quarantine.
        assert len(results) == 3
        assert all(r.error is not None for r in results)
        assert len(batcher.quarantine) == 3
        paths = {e.path for e in batcher.quarantine}
        assert paths == {"lib/b0.fb2", "lib/b1.fb2", "lib/b2.fb2"}
        reasons = {e.reason for e in batcher.quarantine}
        assert any("UNIQUE" in r for r in reasons)
        assert any("truncation" in r for r in reasons)
        assert any("unknown" in r for r in reasons)

    def test_counters_accurate_after_retry_quarantine(self, monkeypatch):
        """Счётчики точны после retry/quarantine."""
        # Пачка из 2 книг; transient 2 раза, потом успех.
        call_count = {"n": 0}

        def write_side_effect(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] <= 2:
                raise OperationalError("deadlock detected")
            return Mock()

        writer = Mock()
        writer.prepare.return_value = PreparedBook([], [], [])
        writer.write.side_effect = write_side_effect

        monkeypatch.setattr("opds_catalog.services.scan_batcher._sleep", lambda s: None)
        monkeypatch.setattr(
            "opds_catalog.services.scan_batcher.transaction.atomic",
            lambda: _nullcontext(),
        )

        batcher = ScanBatcher(writer, batch_size=2, logger=Mock(), max_attempts=3)
        batcher.add(
            Mock(), file=make_filespec("b1.fb2"), catalog=make_catalog(), cat_type=0
        )
        batcher.add(
            Mock(), file=make_filespec("b2.fb2"), catalog=make_catalog(), cat_type=0
        )
        results = batcher.flush()

        # Успешные flush: 2 книги записаны.
        assert batcher.flushed_count == 2
        assert all(r.error is None for r in results)
        # Quarantine пуст.
        assert batcher.quarantine == []
