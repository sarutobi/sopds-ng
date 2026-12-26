"""Тесты чанкизации books_del_phisical (DEBT-CAT-06, T5).

Проверяют:
- (а) число delete-вызовов == ceil(N / chunk_size);
- (б) каждый delete затрагивает не более chunk_size pk;
- (в) суммарно удалено == N; разбивка по моделям агрегируется.

Механизм: мок Book.objects с подсчётом вызовов delete и аргументов pk__in.
Дополнительный тест на реальной БД (малый набор) — агрегация возврата.
"""

import math
from unittest.mock import MagicMock, patch

import pytest

from opds_catalog.services import scanner


class TestBooksDelPhisicalChunkingMock:
    """Тесты чанкизации удаления книг (мок Book.objects)."""

    def test_chunking_10k_records_with_chunk_1000(self):
        """Выборка 10k+ строк: удаление разбито на несколько транзакций.

        (а) Число delete-вызовов == ceil(N / chunk_size).
        (б) Каждый delete затрагивает не более chunk_size pk.
        """
        # Arrange
        n_records = 10_500  # N > 10k
        chunk_size = 1000
        expected_chunks = math.ceil(n_records / chunk_size)

        # Собираем псевдоданные: какие pk__in будут передаваться
        captured_chunks = []

        # Mock QuerySet для filter(avail__lte=1)
        mock_qs = MagicMock()
        mock_qs.values_list = MagicMock(return_value=list(range(1, n_records + 1)))

        # Mock для filter(avail__lte=1, pk__in=chunk)
        mock_chunk_qs = MagicMock()

        def capture_delete():
            # Захватываем размер chunk из pk__in
            call_kwargs = mock_chunk_qs.filter.call_args
            if call_kwargs and "pk__in" in call_kwargs[1]:
                pk_chunk = call_kwargs[1]["pk__in"]
                captured_chunks.append(len(pk_chunk))
            # Возвращаем (deleted_count, breakdown_dict)
            chunk_len = captured_chunks[-1] if captured_chunks else 0
            return (chunk_len, {"opds_catalog.book": chunk_len})

        mock_chunk_qs.delete = capture_delete

        # Мок Book.objects.filter
        filter_call_count = {"n": 0}

        def book_objects_filter(**kwargs):
            filter_call_count["n"] += 1
            if "pk__in" not in kwargs:
                # Первый вызов: filter(avail__lte=1) — вернём qs с values_list
                return mock_qs
            # Второй вызов: filter(avail__lte=1, pk__in=chunk) — вернём chunk_qs
            mock_chunk_qs.filter.call_args = ((), kwargs)
            return mock_chunk_qs

        # Mock config для обхода constance БД-запроса
        mock_config_obj = MagicMock()
        mock_config_obj.SCAN_DELETE_CHUNK_SIZE = chunk_size

        with patch.object(scanner.Book, "objects") as mock_objects:
            mock_objects.filter.side_effect = book_objects_filter

            with patch("opds_catalog.services.scanner.catalog_config", mock_config_obj):
                # Act
                scanner.books_del_phisical()

        # Assert
        # (а) Число delete-вызовов == ceil(N / chunk_size)
        assert len(captured_chunks) == expected_chunks, (
            f"Ожидалось {expected_chunks} delete-вызовов, "
            f"получено {len(captured_chunks)}"
        )

        # (б) Каждый delete затрагивает не более chunk_size pk
        for i, chunk_len in enumerate(captured_chunks):
            assert chunk_len <= chunk_size, (
                f"Chunk {i}: размер {chunk_len} превышает chunk_size {chunk_size}"
            )

        # Проверим, что все чанки покрывают N записей
        total_pks = sum(captured_chunks)
        assert total_pks == n_records, (
            f"Суммарно pk: {total_pks}, ожидалось {n_records}"
        )

    def test_aggregation_return_value(self):
        """Проверка агрегации возврата (int, dict) при чанкизации."""
        # Arrange
        n_records = 2_500
        chunk_size = 1000
        expected_chunks = math.ceil(n_records / chunk_size)

        # Создаём mock с предсказуемыми результатами delete для каждого чанка
        mock_results = []
        for i in range(expected_chunks):
            # Первые чанки полные, последний может быть неполным
            chunk_len = min(chunk_size, n_records - i * chunk_size)
            mock_results.append((chunk_len, {"opds_catalog.book": chunk_len}))

        call_count = {"current": 0}
        captured_chunks = []

        def capture_delete():
            idx = call_count["current"]
            call_count["current"] += 1
            if idx < len(mock_results):
                return mock_results[idx]
            return (0, {})

        # Mock QuerySet для filter(avail__lte=1)
        mock_qs = MagicMock()
        mock_qs.values_list = MagicMock(return_value=list(range(1, n_records + 1)))

        # Mock для filter(avail__lte=1, pk__in=chunk)
        mock_chunk_qs = MagicMock()
        mock_chunk_qs.delete = capture_delete

        # Мок Book.objects.filter
        def book_objects_filter(**kwargs):
            if "pk__in" not in kwargs:
                # Первый вызов: filter(avail__lte=1) — вернём qs с values_list
                return mock_qs
            # Второй вызов: filter(avail__lte=1, pk__in=chunk) — вернём chunk_qs
            mock_chunk_qs.filter.call_args = ((), kwargs)
            # Захватим размер chunk
            if "pk__in" in kwargs:
                captured_chunks.append(len(kwargs["pk__in"]))
            return mock_chunk_qs

        # Mock config для обхода constance БД-запроса
        mock_config_obj = MagicMock()
        mock_config_obj.SCAN_DELETE_CHUNK_SIZE = chunk_size

        with patch.object(scanner.Book, "objects") as mock_objects:
            mock_objects.filter.side_effect = book_objects_filter

            with patch("opds_catalog.services.scanner.catalog_config", mock_config_obj):
                # Act
                result = scanner.books_del_phisical()

        # Assert
        # (в) Суммарно удалено == N
        total_deleted, breakdown = result
        expected_total = sum(r[0] for r in mock_results)
        assert total_deleted == expected_total, (
            f"Ожидалось {expected_total} удалено, получено {total_deleted}"
        )

        # Проверим агрегацию dict
        expected_book_count = sum(r[1]["opds_catalog.book"] for r in mock_results)
        assert breakdown["opds_catalog.book"] == expected_book_count, (
            f"Ожидалось {expected_book_count} книг в breakdown, "
            f"получено {breakdown['opds_catalog.book']}"
        )

        # Проверим, что все чанки покрывают N записей
        total_pks = sum(captured_chunks)
        assert total_pks == n_records, (
            f"Суммарно pk: {total_pks}, ожидалось {n_records}"
        )

    def test_empty_selection_no_deletes(self):
        """Пустая выборка: delete не вызывается."""
        mock_qs = MagicMock()
        mock_qs.values_list = MagicMock(return_value=[])

        mock_chunk_qs = MagicMock()
        delete_calls = []

        def capture_delete():
            delete_calls.append(1)
            return (0, {})

        mock_chunk_qs.delete = capture_delete

        # Мок Book.objects.filter
        def book_objects_filter(**kwargs):
            if "pk__in" not in kwargs:
                # Первый вызов: filter(avail__lte=1) — вернём qs с values_list
                return mock_qs
            # Второй вызов: filter(avail__lte=1, pk__in=chunk) — вернём chunk_qs
            mock_chunk_qs.filter.call_args = ((), kwargs)
            return mock_chunk_qs

        # Mock config для обхода constance БД-запроса
        mock_config_obj = MagicMock()
        mock_config_obj.SCAN_DELETE_CHUNK_SIZE = 1000

        with patch.object(scanner.Book, "objects") as mock_objects:
            mock_objects.filter.side_effect = book_objects_filter

            with patch("opds_catalog.services.scanner.catalog_config", mock_config_obj):
                # Act
                result = scanner.books_del_phisical()

        # Assert
        # Пустая выборка: delete не вызывается
        assert len(delete_calls) == 0
        assert result == (0, {})


@pytest.mark.django_db
class TestBooksDelPhisicalRealDB:
    """Тест агрегации возврата на реальной БД (малый набор)."""

    def test_small_dataset_aggregation(self, catalog):
        """Малый набор книг: агрегация возврата корректна."""
        from opds_catalog.models import Book

        # Создаём 5 книг с avail=1 (подлежат удалению)
        books_to_delete = []
        for i in range(5):
            book = Book.objects.create(
                filename=f"test_book_{i}.fb2",
                path=".",
                filesize=1024,
                format="fb2",
                cat_type=0,
                docdate="2023-01-01",
                lang="ru",
                title=f"Book {i}",
                search_title=f"BOOK {i}",
                annotation=f"Annotation {i}",
                avail=1,  # Подлежит удалению
                catalog=catalog,
            )
            books_to_delete.append(book)

        # Создаём 2 книги с avail=2 (не подлежат удалению)
        for i in range(2):
            Book.objects.create(
                filename=f"keep_book_{i}.fb2",
                path=".",
                filesize=1024,
                format="fb2",
                cat_type=0,
                docdate="2023-01-01",
                lang="ru",
                title=f"Keep Book {i}",
                search_title=f"KEEP BOOK {i}",
                annotation=f"Annotation {i}",
                avail=2,  # Не подлежит удалению
                catalog=catalog,
            )

        # Act
        result = scanner.books_del_phisical()

        # Assert
        total_deleted, breakdown = result

        # Проверим контракт возврата
        assert isinstance(total_deleted, int)
        assert isinstance(breakdown, dict)

        # Проверим, что удалено 5 книг
        assert total_deleted == 5, f"Ожидалось 5 удалено, получено {total_deleted}"

        # Проверим, что книги с avail=2 остались
        assert Book.objects.filter(avail=2).count() == 2

        # Проверим, что книги с avail=1 удалены
        assert Book.objects.filter(avail=1).count() == 0

    def test_no_books_to_delete(self, catalog):
        """Нет книг для удаления: возврат (0, {})."""
        from opds_catalog.models import Book

        # Создаём книги только с avail=2 (не подлежат удалению)
        for i in range(3):
            Book.objects.create(
                filename=f"keep_book_{i}.fb2",
                path=".",
                filesize=1024,
                format="fb2",
                cat_type=0,
                docdate="2023-01-01",
                lang="ru",
                title=f"Keep Book {i}",
                search_title=f"KEEP BOOK {i}",
                annotation=f"Annotation {i}",
                avail=2,  # Не подлежит удалению
                catalog=catalog,
            )

        # Act
        result = scanner.books_del_phisical()

        # Assert
        total_deleted, breakdown = result
        assert total_deleted == 0
        # В Django breakdown может содержать другие модели (например, связанные)
        # но не должно быть books
        assert (
            "opds_catalog.book" not in breakdown or breakdown["opds_catalog.book"] == 0
        )
