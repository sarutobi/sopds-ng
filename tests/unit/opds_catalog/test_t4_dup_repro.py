"""Репродукция дублирования quarantine-записей в bad_books (верификация T4).

Проверяет acceptance «Статистика точна после retry/quarantine»:
одна сбойная книга → ровно одна запись в bad_books.
"""

from unittest.mock import Mock

import pytest
from django.db import IntegrityError

from opds_catalog.services.scan_batcher import FlushResult
from opds_catalog.services.scan_errors import QuarantineEntry
from opds_catalog.sopdscan import opdsScanner


def _make_result_with_error():
    pending = Mock()
    pending.file.rel_path = "lib"
    pending.file.filename = "bad1.fb2"
    pending.cat_type = 0
    return FlushResult(
        pending=pending, outcome=None, error=IntegrityError("UNIQUE constraint failed")
    )


@pytest.mark.django_db
def test_bad_books_no_duplicate_on_single_flush():
    """Одна сбойная книга пачки → ровно 1 запись в bad_books (не 2)."""
    scanner = opdsScanner()
    result = _make_result_with_error()
    entry = QuarantineEntry(path="lib/bad1.fb2", reason="UNIQUE", kind="persistent")

    fake_batcher = Mock()
    fake_batcher.flush.return_value = [result]
    # T4-fix: drain_quarantine() возвращает список и очищает _quarantine.
    fake_batcher.drain_quarantine.return_value = [entry]
    scanner.batcher = fake_batcher

    scanner.flush()

    # Ожидание: 1 сбойная книга = 1 запись в quarantine-списке.
    assert len(scanner.bad_books) == 1, (
        f"Дублирование: ожидалась 1 запись, получено {len(scanner.bad_books)}: "
        f"{[(e.path, e.kind) for e in scanner.bad_books]}"
    )


@pytest.mark.django_db
def test_bad_books_no_duplicate_on_repeated_flush():
    """Повторный flush() не дублирует записи из batcher.drain_quarantine()."""
    scanner = opdsScanner()
    result = _make_result_with_error()
    entry = QuarantineEntry(path="lib/bad1.fb2", reason="UNIQUE", kind="persistent")

    fake_batcher = Mock()
    fake_batcher.flush.return_value = [result]
    # T4-fix: drain_quarantine() возвращает [entry] при первом вызове,
    # и [] при повторных (очистка _quarantine).
    fake_batcher.drain_quarantine.side_effect = [[entry], []]
    scanner.batcher = fake_batcher

    scanner.flush()
    scanner.flush()  # второй flush — drain_quarantine() вернёт []

    # Ожидание: по-прежнему 1 сбойная книга (не 2 или 4).
    assert len(scanner.bad_books) == 1, (
        f"Дублирование при повторном flush: ожидалась 1 запись, "
        f"получено {len(scanner.bad_books)}"
    )


@pytest.mark.django_db
def test_transient_retry_exhausted_kind_transient():
    """Transient с исчерпанием retry → ровно 1 запись в bad_books, kind='transient'.

    T4-fix: проверка корректной классификации kind для transient-ошибок.
    """
    scanner = opdsScanner()

    # Создаём transient-ошибку (OperationalError — не access denied/unavailable).
    from django.db.utils import OperationalError

    pending = Mock()
    pending.file.rel_path = "lib"
    pending.file.filename = "bad2.fb2"
    pending.cat_type = 0

    result = FlushResult(
        pending=pending,
        outcome=None,
        error=OperationalError("deadlock detected"),
    )
    entry = QuarantineEntry(
        path="lib/bad2.fb2",
        reason="deadlock detected",
        kind="transient",
    )

    fake_batcher = Mock()
    fake_batcher.flush.return_value = [result]
    fake_batcher.drain_quarantine.return_value = [entry]
    scanner.batcher = fake_batcher

    scanner.flush()

    # Ожидание: 1 запись с kind="transient".
    assert len(scanner.bad_books) == 1, (
        f"Ожидалась 1 запись, получено {len(scanner.bad_books)}"
    )
    assert scanner.bad_books[0].kind == "transient", (
        f"Ожидался kind='transient', получен '{scanner.bad_books[0].kind}'"
    )
