"""Тесты обновления счётчиков в процессе скана.

Проверяют, что после записи каждой пачки книг счётчики в таблице Counter
обновляются: books-счётчик — на каждом flush, остальные — с троттлингом.
"""

import time
from unittest.mock import Mock, patch

import pytest

from opds_catalog.models import Counter, counter_allbooks
from opds_catalog.sopdscan import COUNTER_REFRESH_INTERVAL_SEC, opdsScanner


@pytest.mark.django_db
class TestCounterRefreshDuringScan:
    """Тесты обновления счётчиков в процессе скана."""

    def test_books_counter_updated_after_flush(self, catalog):
        """Books-счётчик обновляется после каждой записанной пачки."""
        scanner = opdsScanner(counter_interval=999999)  # троттлинг отключён

        # Изначально счётчик = 0
        assert Counter.objects.get_counter(counter_allbooks) == 0

        # Эмулируем успешную запись пачки
        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = True
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        scanner._apply_batch_results([result])

        # Books-счётчик должен обновиться (даже если книг в БД нет — count=0)
        # Но refresh_books() вызвался — проверяем через mock
        with patch.object(Counter.objects, "refresh_books") as mock_refresh:
            scanner._apply_batch_results([result])
            mock_refresh.assert_called_once()

    def test_other_counters_throttled(self, catalog):
        """Остальные счётчики обновляются с троттлингом (не на каждом flush)."""
        scanner = opdsScanner(counter_interval=30.0)

        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = True
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        # Первый flush — троттлинг не сработал (last_refresh=0, now > 30)
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            # При первом вызове троттлинг должен сработать (now - 0 >= 30)
            mock_update.assert_called_once()

        # Второй flush сразу — троттлинг не сработал (now - last < 30)
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            mock_update.assert_not_called()

        # Третий flush после "прохождения" интервала — троттлинг сработал
        scanner._last_counters_refresh = time.time() - 31
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            mock_update.assert_called_once()

    def test_books_counter_always_updated(self, catalog):
        """Books-счётчик обновляется на каждом flush даже при троттлинге."""
        scanner = opdsScanner(counter_interval=999999)

        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = True
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        # Первый flush
        with patch.object(Counter.objects, "refresh_books") as mock_refresh:
            scanner._apply_batch_results([result])
            mock_refresh.assert_called_once()

        # Второй flush сразу — books всё равно обновляется
        with patch.object(Counter.objects, "refresh_books") as mock_refresh:
            scanner._apply_batch_results([result])
            mock_refresh.assert_called_once()

    def test_no_refresh_on_skipped_only(self, catalog):
        """Счётчики не обновляются, если в пачке только skipped-книги."""
        scanner = opdsScanner(counter_interval=0)  # троттлинг отключён

        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = False  # skipped
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        with patch.object(Counter.objects, "refresh_books") as mock_refresh:
            scanner._apply_batch_results([result])
            mock_refresh.assert_not_called()

    def test_error_in_counter_refresh_doesnt_crash_scan(self, catalog):
        """Ошибка обновления счётчиков не роняет скан."""
        scanner = opdsScanner(counter_interval=0)

        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = True
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        # Эмулируем ошибку в refresh_books
        with patch.object(
            Counter.objects, "refresh_books", side_effect=Exception("DB error")
        ):
            # Не должно быть исключения
            scanner._apply_batch_results([result])
            # Скан продолжил работу — статистика обновилась
            assert scanner.books_added == 1

    def test_custom_counter_interval(self, catalog):
        """Кастомный интервал троттлинга используется."""
        custom_interval = 60.0
        scanner = opdsScanner(counter_interval=custom_interval)

        assert scanner._counter_interval == custom_interval

        result = Mock()
        result.error = None
        result.outcome = Mock()
        result.outcome.created = True
        result.pending.file.filename = "test.fb2"
        result.pending.cat_type = 0

        # Первый flush — троттлинг сработал
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            mock_update.assert_called_once()

        # Второй flush через 30 сек — троттлинг НЕ сработал (интервал 60)
        scanner._last_counters_refresh = time.time() - 30
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            mock_update.assert_not_called()

        # Третий flush через 61 сек — троттлинг сработал
        scanner._last_counters_refresh = time.time() - 61
        with patch.object(Counter.objects, "update_known_counters") as mock_update:
            scanner._apply_batch_results([result])
            mock_update.assert_called_once()

    def test_default_interval_constant(self):
        """Интервал по умолчанию — 30 секунд."""
        assert COUNTER_REFRESH_INTERVAL_SEC == 30.0

        scanner = opdsScanner()
        assert scanner._counter_interval == COUNTER_REFRESH_INTERVAL_SEC
