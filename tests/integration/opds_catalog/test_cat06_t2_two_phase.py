"""Интеграционные тесты двухфазной записи (DEBT-CAT-06, T2).

Проверяют AC T2:
- (а) кэш валиден после отката фазы 2 (справочники фазы 1 закоммичены,
  evict не нужен);
- (б) битая книга не топит пачку — остальные коммитятся;
- (в) FK-целостность: нет ссылок на откатанные строки;
- (г) фаза 1 autocommit: при ошибке создания справочника кэш не отравлен.
"""

from unittest.mock import patch

import pytest

from book_tools.dto import Author, BookMetadata, Series
from opds_catalog.constants import CAT_NORMAL
from opds_catalog.models import Author as AuthorModel
from opds_catalog.models import Book, Catalog, Genre
from opds_catalog.models import Series as SeriesModel
from opds_catalog.services.book_writer import BookWriter, FileSpec
from opds_catalog.services.scan_batcher import ScanBatcher


@pytest.fixture
def catalog(db):
    """Фикстура: создаёт каталог для тестов."""
    return Catalog.objects.create(
        cat_name="test_catalog",
        path="/test/lib",
        cat_size=100,
        cat_type=CAT_NORMAL,
    )


@pytest.fixture
def logger():
    import logging

    return logging.getLogger("test.cat06_t2")


def make_file(filename):
    return FileSpec(
        path=f"/test/lib/{filename}",
        filename=filename,
        rel_path=f"lib/{filename}",
        extension="fb2",
        file_size=1024,
    )


@pytest.mark.django_db
class TestCacheValidityAfterPhase2Rollback:
    """(а) Кэш валиден после отката фазы 2."""

    def test_cache_valid_after_phase2_rollback(self, catalog, logger):
        """Справочники фазы 1 закоммичены, кэш валиден после отката фазы 2."""
        writer = BookWriter(logger=logger)
        # batch_size=4 — больше 3 добавляемых книг, чтобы flush НЕ сработал
        # автоматически при add (иначе буфер опустеет до ручного flush).
        batcher = ScanBatcher(writer, batch_size=4, logger=logger)

        meta1 = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Author 1", last_name="Authorov")],
            genres=["Genre 1"],
            series=[Series(name="Series 1", series_no=1)],
        )
        meta2 = BookMetadata(
            title="Book 2",
            authors=[Author(full_name="Author 2", last_name="Authorov2")],
        )
        meta3 = BookMetadata(title="Book 3")

        # Фаза 1: prepare (autocommit) — справочники создаются и коммитятся.
        # Добавляем 3 книги при batch_size=4, чтобы flush НЕ сработал автоматически.
        batcher.add(
            meta1, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta2, file=make_file("book2.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta3, file=make_file("book3.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )

        # Проверяем, что справочники созданы в БД (фаза 1 autocommit).
        assert AuthorModel.objects.filter(search_full_name="AUTHOROV").exists()
        assert Genre.objects.filter(genre="genre 1").exists()
        assert SeriesModel.objects.filter(ser="Series 1").exists()

        # Фаза 2: write (в atomic) — имитируем ошибку записи книги.
        with patch.object(writer, "write", side_effect=RuntimeError("DB error")):
            results = batcher.flush()

        # Все 3 записи должны иметь ошибку.
        assert len(results) == 3
        assert all(r.error is not None for r in results)

        # Ключевая проверка: кэш валиден — справочники закоммичены (фаза 1).
        assert len(writer._authors) > 0
        assert len(writer._genres) > 0
        assert len(writer._series) > 0

        # Справочники всё ещё в БД (не откатились).
        assert AuthorModel.objects.filter(search_full_name="AUTHOROV").exists()
        assert Genre.objects.filter(genre="genre 1").exists()
        assert SeriesModel.objects.filter(ser="Series 1").exists()


@pytest.mark.django_db
class TestBrokenBookDoesNotDrownBatch:
    """(б) Битая книга не топит пачку — остальные коммитятся."""

    def test_broken_book_doesnt_drown_batch(self, catalog, logger):
        """Битая книга откатывается к savepoint, остальные коммитятся."""
        writer = BookWriter(logger=logger)
        # batch_size=5 — больше 4 добавляемых книг, чтобы flush НЕ сработал
        # автоматически при add (иначе буфер опустеет до ручного flush).
        batcher = ScanBatcher(writer, batch_size=5, logger=logger)

        meta1 = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Author 1", last_name="Authorov")],
        )
        meta2 = BookMetadata(
            title="Book 2",
            authors=[Author(full_name="Author 2", last_name="Authorov2")],
        )
        meta3 = BookMetadata(
            title="Book 3",
            authors=[Author(full_name="Author 3", last_name="Authorov3")],
        )
        meta4 = BookMetadata(title="Book 4")

        # Добавляем 4 книги при batch_size=5 — flush НЕ сработает автоматически.
        batcher.add(
            meta1, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta2, file=make_file("book2.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta3, file=make_file("book3.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta4, file=make_file("book4.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )

        # Имитируем ошибку записи для book2.fb2.
        original_write = writer.write

        def write_with_error(prepared, *, meta, file, catalog, cat_type):
            if file.filename == "book2.fb2":
                raise RuntimeError("Simulated book write error")
            return original_write(
                prepared, meta=meta, file=file, catalog=catalog, cat_type=cat_type
            )

        with patch.object(writer, "write", side_effect=write_with_error):
            results = batcher.flush()

        # book1, book3, book4 — успешны, book2 — ошибка.
        assert len(results) == 4
        assert results[0].error is None  # book1
        assert results[1].error is not None  # book2
        assert results[2].error is None  # book3
        assert results[3].error is None  # book4

        # book1, book3, book4 записаны в БД.
        assert Book.objects.filter(filename="book1.fb2").exists()
        assert Book.objects.filter(filename="book3.fb2").exists()
        assert Book.objects.filter(filename="book4.fb2").exists()
        # book2 НЕ записана (откат к savepoint).
        assert not Book.objects.filter(filename="book2.fb2").exists()


@pytest.mark.django_db
class TestFKIntegrityAfterRollback:
    """(в) FK-целостность: нет ссылок на откатанные строки."""

    def test_no_fk_references_to_rolled_back_rows(self, catalog, logger):
        """После savepoint-отката книги нет ссылок на её связи."""
        writer = BookWriter(logger=logger)
        # batch_size=4 — больше 3 добавляемых книг, чтобы flush НЕ сработал
        # автоматически при add (иначе буфер опустеет до ручного flush).
        batcher = ScanBatcher(writer, batch_size=4, logger=logger)

        meta1 = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Author 1", last_name="Authorov")],
            genres=["Genre 1"],
        )
        meta2 = BookMetadata(
            title="Book 2",
            authors=[Author(full_name="Author 2", last_name="Authorov2")],
            genres=["Genre 2"],
        )
        meta3 = BookMetadata(title="Book 3")

        # Добавляем 3 книги при batch_size=4 — flush НЕ сработает автоматически.
        batcher.add(
            meta1, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta2, file=make_file("book2.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        batcher.add(
            meta3, file=make_file("book3.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )

        # Имитируем ошибку записи для book1.fb2.
        original_write = writer.write

        def write_with_error(prepared, *, meta, file, catalog, cat_type):
            if file.filename == "book1.fb2":
                raise RuntimeError("Simulated book write error")
            return original_write(
                prepared, meta=meta, file=file, catalog=catalog, cat_type=cat_type
            )

        with patch.object(writer, "write", side_effect=write_with_error):
            results = batcher.flush()

        # book1 — ошибка, book2 и book3 — успешны.
        assert results[0].error is not None
        assert results[1].error is None
        assert results[2].error is None

        # book2 записана, book1 — нет.
        book2 = Book.objects.filter(filename="book2.fb2").first()
        assert book2 is not None

        # Проверяем FK-целостность: у book2 есть связи.
        assert book2.authors.count() == 1
        assert book2.genres.count() == 1

        # book1 не существует в БД.
        assert not Book.objects.filter(filename="book1.fb2").exists()


@pytest.mark.django_db(transaction=True)
class TestPhase1Autocommit:
    """(г) Фаза 1 autocommit: при ошибке создания справочника кэш не отравлен."""

    def test_failed_create_not_in_cache(self, catalog, logger):
        """Если create справочника упал, он не попадает в кэш."""
        writer = BookWriter(logger=logger)

        meta = BookMetadata(
            title="Test Book",
            authors=[Author(full_name="Author 1", last_name="Authorov")],
        )

        # Имитируем ошибку при создании автора.
        with patch.object(
            AuthorModel.objects, "create", side_effect=RuntimeError("Create failed")
        ):
            with pytest.raises(RuntimeError):
                writer.prepare(meta)

        # Кэш не должен содержать упавшего автора.
        assert len(writer._authors) == 0

    def test_prepare_outside_atomic(self, catalog, logger):
        """prepare() выполняется вне atomic (autocommit)."""
        from django.db import connection

        writer = BookWriter(logger=logger)
        meta = BookMetadata(
            title="Test Book",
            authors=[Author(full_name="Author 1", last_name="Authorov")],
        )

        # Проверяем, что prepare() не открывает atomic.
        assert not connection.in_atomic_block

        prepared = writer.prepare(meta)

        # После prepare() всё ещё не в atomic.
        assert not connection.in_atomic_block

        # PreparedBook содержит автора.
        assert len(prepared.authors) == 1
