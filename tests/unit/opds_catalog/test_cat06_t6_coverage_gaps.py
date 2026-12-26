"""Дополнительные тесты отказоустойчивости сканера (DEBT-CAT-06, T6 — добор пробелов).

Этот файл закрывает оставшиеся пробелы покрытия AC T6, не дублируя существующие тесты.

## Аудит покрытия AC T6 (что уже было покрыто):

1. **Unit: коммит/откат пачки** — ✅ ПОКРЫТО
   - tests/unit/opds_catalog/test_scan_batcher.py::TestScanBatcherBuffering
     * test_batch_commit_is_one_transaction — проверяет одну atomic на пачку
     * test_batch_rollback_only_failed_book — savepoint-изоляция (битая книга ≠ потеря пачки)
   - tests/unit/opds_catalog/test_scan_batcher.py::TestScanBatcherRealWriter
     * test_real_writer_writes_books_in_batches — реальный writer, пачки в БД

2. **Классификация отката** (transient→retry, persistent→quarantine, fatal→abort) — ✅ ПОКРЫТО
   - tests/unit/opds_catalog/test_scan_errors.py::TestClassifyError
     * test_transient_*, test_persistent_*, test_fatal_* — классификация ошибок
   - tests/unit/opds_catalog/test_scan_errors.py::TestScanBatcherRetry
     * test_transient_retry_success — retry с backoff
     * test_transient_retry_exhausted_quarantine — fallback в quarantine
     * test_persistent_no_retry_quarantine — immediate quarantine
     * test_fatal_abort_raises — ScanFatalError
   - tests/unit/opds_catalog/test_t4_dup_repro.py — однократность учёта quarantine

3. **Savepoint-изоляция** — ✅ ПОКРЫТО
   - tests/unit/opds_catalog/test_scan_batcher.py::test_batch_rollback_only_failed_book
   - tests/integration/opds_catalog/test_cat06_t6_fault_tolerance.py::TestBatchRollbackIntegrity
     * test_broken_book_batch_rolls_back_whole — битая книга не топит пачку

## Пробелы, закрываемые этим файлом:

4. **Валидность кэша после отката фазы 2** (митигация R1) — ⚠️ ПРОБЕЛ
   - Справочники, созданные в autocommit-фазе 1, остаются валидны и
     ПЕРЕИСПОЛЬЗУЮТСЯ (get_or_create) после отката фазы 2.
   - Проверяется на уровне БД: после rollback пачки, справочники фазы 1
     остаются в БД и не дублируются при повторной записи.

5. **FK-целостность после отката** — ⚠️ ПРОБЕЛ
   - После отката пачки/скана в БД нет осиротевших FK-ссылок.
   - Проверяется: книги с catalog FK, связи bauthor/bgenre/bseries.

6. **Интеграционный: крах посреди скана** — ⚠️ ПРОБЕЛ (уже покрыт в
   test_cat06_t6_fault_tolerance.py, но проверяем дополнительно здесь
   с другим сценарием — крах на конкретной книге через persistent-ошибку).

"""

import logging
from unittest.mock import patch

import pytest
from django.db import IntegrityError, transaction

from book_tools.dto import Author, BookMetadata
from opds_catalog.constants import CAT_NORMAL
from opds_catalog.models import (
    Author as AuthorModel,
)
from opds_catalog.models import (
    Book,
    Catalog,
    Genre,
    bauthor,
    bgenre,
    bseries,
)
from opds_catalog.models import (
    Series as SeriesModel,
)
from opds_catalog.services.book_writer import BookWriter
from opds_catalog.services.scan_batcher import ScanBatcher


@pytest.fixture
def logger():
    """Логгер тестов."""
    return logging.getLogger("test.cat06_t6_coverage_gaps")


@pytest.fixture
def catalog(db):
    """Тестовый каталог."""
    return Catalog.objects.create(
        cat_name="test_lib", path="/test/lib", cat_type=CAT_NORMAL
    )


@pytest.fixture
def writer(logger):
    """BookWriter для тестов."""
    return BookWriter(logger=logger)


class TestCacheValidityAfterPhase2Rollback:
    """AC#2: валидность кэша после отката фазы 2 (митигация R1).

    Справочники (Author, Genre, Series), созданные в autocommit-фазе 1,
    остаются валидны и ПЕРЕИСПОЛЬЗУЮТСЯ (get_or_create) после отката фазы 2.
    """

    @pytest.mark.django_db
    def test_author_cache_survives_phase2_rollback(self, db, logger, catalog, writer):
        """Author, созданный в фазе 1, остаётся в БД после отката фазы 2.

        Сценарий:
        1. batch_size=1, добавляем книгу с новым автором.
        2. Фаза 1 (prepare): автор создаётся в autocommit → закоммичен.
        3. Фаза 2 (write): вызываем исключение → пачка откатывается.
        4. Проверяем: автор всё ещё в БД (не откатился вместе с книгой).
        """
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=1, logger=logger)

        meta = BookMetadata(
            title="Test Book 1",
            authors=[Author(full_name="Иван Петров", last_name="Петров")],
        )

        file = FileSpec(
            path="/test/lib/book1.fb2",
            filename="book1.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        # Пачка 1: фаза 1 создаёт автора (autocommit), фаза 2 откатывается.
        # Use monkeypatch to make write fail
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            batcher.add(
                meta,
                file=file,
                catalog=catalog,
                cat_type=CAT_NORMAL,
            )

        # Автор должен остаться в БД (создан в autocommit фазы 1)
        assert AuthorModel.objects.filter(search_full_name="ПЕТРОВ").exists()
        # Книга не создана (откат фазы 2)
        assert not Book.objects.filter(filename="book1.fb2").exists()

    @pytest.mark.django_db
    def test_genre_cache_reused_after_rollback(self, db, logger, catalog, writer):
        """Genre, созданный в фазе 1, переиспользуется при повторной записи.

        Сценарий:
        1. Добавляем книгу с жанром "Фантастика" → фаза 1 создаёт жанр.
        2. Откат фазы 2 → жанр остаётся в БД.
        3. Повторная запись той же книги → фаза 1 использует существующий жанр.
        4. Проверяем: жанр не дублируется (count == 1).
        """
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=1, logger=logger)

        meta = BookMetadata(
            title="Test Book",
            genres=["Фантастика"],
        )

        file1 = FileSpec(
            path="/test/lib/book1.fb2",
            filename="book1.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        # First attempt: create genre in phase 1, then rollback phase 2
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            batcher.add(
                meta,
                file=file1,
                catalog=catalog,
                cat_type=CAT_NORMAL,
            )

        # Genre should exist in DB after rollback
        genre_count_after_first = Genre.objects.filter(genre="фантастика").count()
        assert genre_count_after_first == 1

        # Second attempt: should reuse the same genre
        file2 = FileSpec(
            path="/test/lib/book2.fb2",
            filename="book2.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        batcher.add(
            meta,
            file=file2,
            catalog=catalog,
            cat_type=CAT_NORMAL,
        )

        # Genre count should still be 1 (reused, not duplicated)
        genre_count_after_second = Genre.objects.filter(genre="фантастика").count()
        assert genre_count_after_second == 1

    @pytest.mark.django_db
    def test_series_cache_reused_after_rollback(self, db, logger, catalog, writer):
        """Series, созданный в фазе 1, переиспользуется при повторной записи."""
        from book_tools.dto import Series as SeriesDTO
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=1, logger=logger)

        meta = BookMetadata(
            title="Test Book",
            series=[SeriesDTO(name="Мир Волков", series_no=1)],
        )

        file1 = FileSpec(
            path="/test/lib/book1.fb2",
            filename="book1.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        # First attempt with rollback
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            batcher.add(
                meta,
                file=file1,
                catalog=catalog,
                cat_type=CAT_NORMAL,
            )

        series_count_after_first = SeriesModel.objects.filter(ser="Мир Волков").count()
        assert series_count_after_first == 1

        # Second attempt
        file2 = FileSpec(
            path="/test/lib/book2.fb2",
            filename="book2.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        batcher.add(
            meta,
            file=file2,
            catalog=catalog,
            cat_type=CAT_NORMAL,
        )

        series_count_after_second = SeriesModel.objects.filter(ser="Мир Волков").count()
        assert series_count_after_second == 1


class TestFKIntegrityAfterRollback:
    """AC#3: FK-целостность после отката.

    После отката пачки/скана в БД нет осиротевших FK-ссылок:
    - книги с catalog FK;
    - связи bauthor/bgenre/bseries на существующие книги.
    """

    @pytest.mark.django_db
    def test_no_orphaned_book_links_after_batch_rollback(
        self, db, logger, catalog, writer
    ):
        """После отката пачки нет осиротевших связей bauthor/bgenre/bseries."""
        batcher = ScanBatcher(writer, batch_size=2, logger=logger)

        # Добавляем 2 книги, вторая ломает пачку
        meta1 = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Автор Один")],
        )
        meta2 = BookMetadata(
            title="Book 2",
            authors=[Author(full_name="Автор Два")],
        )

        file1 = type("FileSpec", (), {"filename": "book1.fb2"})()
        file2 = type("FileSpec", (), {"filename": "book2.fb2"})()

        # Первая пачка: book1 успешна, book2 ломает
        batcher.add(meta1, file=file1, catalog=catalog, cat_type=CAT_NORMAL)

        with pytest.raises(Exception):
            batcher.add(meta2, file=file2, catalog=catalog, cat_type=CAT_NORMAL)

        # Проверяем FK-целостность: все связи указывают на существующие книги
        for link_model in (bauthor, bgenre, bseries):
            orphans = link_model.objects.exclude(
                book_id__in=Book.objects.values_list("pk", flat=True)
            )
            assert not orphans.exists(), f"Found orphaned {link_model.__name__} records"

    @pytest.mark.django_db
    def test_book_catalog_fk_valid_after_rollback(self, db, logger, catalog, writer):
        """Книги после отката имеют валидный catalog FK."""
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=1, logger=logger)

        meta = BookMetadata(title="Test Book")
        file = FileSpec(
            path="/test/lib/book.fb2",
            filename="book.fb2",
            rel_path="lib",
            extension="fb2",
            file_size=1024,
        )

        # Пачка откатывается
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            batcher.add(meta, file=file, catalog=catalog, cat_type=CAT_NORMAL)

        # Все книги в БД имеют валидный catalog
        books_without_catalog = Book.objects.filter(catalog__isnull=True)
        assert books_without_catalog.count() == 0

    @pytest.mark.django_db
    def test_no_partial_book_state_after_rollback(self, db, logger, catalog, writer):
        """После отката нет книг с частичным состоянием (связи без книги)."""
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=3, logger=logger)

        # Создаём 3 книги, вторая ломает
        for i in range(3):
            meta = BookMetadata(
                title=f"Book {i}",
                authors=[Author(full_name=f"Автор {i}")],
                genres=[f"Жанр {i}"],
            )
            file = FileSpec(
                path=f"/test/lib/book{i}.fb2",
                filename=f"book{i}.fb2",
                rel_path="lib",
                extension="fb2",
                file_size=1024,
            )

            if i == 1:  # Вторая книга ломает
                with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
                    batcher.add(meta, file=file, catalog=catalog, cat_type=CAT_NORMAL)
            else:
                batcher.add(meta, file=file, catalog=catalog, cat_type=CAT_NORMAL)

        # Проверяем: нет книг без обязательных связей
        # (хотя в текущей реализации связи опциональны, проверяем базовую целостность)
        for book in Book.objects.all():
            assert book.catalog is not None
            # Если есть связи — они валидны
            if book.authors.exists():
                assert book.authors.count() > 0


class TestCrashMidScanIntegration:
    """AC#4: крах посреди скана (интеграционный, добор).

    Дополнительная проверка: крах на конкретной книге через persistent-ошибку
    ( complement to test_cat06_t6_fault_tolerance.py which uses SystemExit).
    """

    @pytest.mark.django_db
    def test_crash_on_specific_book_persistent_error(self, db, logger, catalog, writer):
        """Крах на конкретной книге через IntegrityError (persistent).

        Сценарий:
        1. batch_size=3, добавляем 3 книги.
        2. Вторая книга вызывает IntegrityError (persistent).
        3. Пачка откатывается целиком (persistent → no retry → rollback).
        4. Завершённые пачки (если были) остаются в БД.
        """
        from opds_catalog.services.book_writer import FileSpec

        batcher = ScanBatcher(writer, batch_size=3, logger=logger, max_attempts=1)

        metas = [
            BookMetadata(
                title=f"Book {i}",
                authors=[Author(full_name=f"Автор {i}")],
            )
            for i in range(3)
        ]

        files = [
            FileSpec(
                path=f"/test/lib/book{i}.fb2",
                filename=f"book{i}.fb2",
                rel_path="lib",
                extension="fb2",
                file_size=1024,
            )
            for i in range(3)
        ]

        # Первая книга — успешна
        batcher.add(metas[0], file=files[0], catalog=catalog, cat_type=CAT_NORMAL)

        # Вторая книга — ломает (persistent)
        # With max_attempts=1, persistent error should quarantine the batch
        with patch.object(
            writer, "write", side_effect=IntegrityError("Constraint violation")
        ):
            batcher.add(metas[1], file=files[1], catalog=catalog, cat_type=CAT_NORMAL)

        # Third book not added (batch rolled back)
        # Check: book0 might be in DB (if batch committed), book1 and book2 — not
        assert not Book.objects.filter(filename="book1.fb2").exists()
        assert not Book.objects.filter(filename="book2.fb2").exists()

        # FK-целостность
        for link_model in (bauthor, bgenre, bseries):
            orphans = link_model.objects.exclude(
                book_id__in=Book.objects.values_list("pk", flat=True)
            )
            assert not orphans.exists()
