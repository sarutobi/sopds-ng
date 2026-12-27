"""Юнит-тесты для BookWriter."""

import pytest

from book_tools.dto import Author as AuthorDTO
from book_tools.dto import BookMetadata
from book_tools.dto import Series as SeriesDTO
from opds_catalog.models import Author, Book, Catalog, Genre, Series
from opds_catalog.services.book_writer import BookWriter, FileSpec


@pytest.mark.django_db
def test_book_writer_basic_save(db):
    """Проверка базового сохранения книги и создания связей."""
    writer = BookWriter()

    meta = BookMetadata(
        title="Test Book",
        authors=[AuthorDTO(raw="Author 1")],
        genres=["Genre 1"],
        series=[SeriesDTO(name="Series 1")],
    )

    file_spec = FileSpec(
        path="/lib",
        filename="book.fb2",
        rel_path="books/book.fb2",
        extension="fb2",
        file_size=1024,
    )

    catalog = Catalog.objects.create(path="/lib", cat_size=100)

    outcome = writer.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)

    assert outcome.created is True
    assert Book.objects.count() == 1
    assert Author.objects.count() == 1
    assert Genre.objects.count() == 1
    assert Series.objects.count() == 1
    assert outcome.authors_linked == 1
    assert outcome.genres_linked == 1
    assert outcome.series_linked == 1


@pytest.mark.django_db
def test_book_writer_idempotency(db):
    """Проверка идемпотентности: повторное сохранение не создает дублей."""
    writer = BookWriter()

    meta = BookMetadata(
        title="Test Book",
        authors=[AuthorDTO(raw="Author 1")],
        genres=["Genre 1"],
        series=[SeriesDTO(name="Series 1")],
    )

    file_spec = FileSpec(
        path="/lib",
        filename="book.fb2",
        rel_path="books/book.fb2",
        extension="fb2",
        file_size=1024,
    )

    catalog = Catalog.objects.create(path="/lib", cat_size=100)

    # Первый прогон
    outcome1 = writer.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)
    assert outcome1.created is True

    # Второй прогон
    outcome2 = writer.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)
    assert outcome2.created is False
    assert Book.objects.count() == 1


@pytest.mark.django_db
def test_normalize_string_split_all_commas(db):
    """ADR-019: фолбэк _normalize_string — сплит по ВСЕМ запятым."""
    writer = BookWriter()

    # Случай из задачи: «Белавина,Нонна,Сергеевна»
    key = writer._normalize_string("Белавина,Нонна,Сергеевна", "author")

    # Ожидаем: БЕЛАВИНА НОННА СЕРГЕЕВНА (запятых нет, пробелы вместо них)
    assert key == "БЕЛАВИНА НОННА СЕРГЕЕВНА"
    assert "," not in key


@pytest.mark.django_db
def test_normalize_string_comma_with_spaces(db):
    """ADR-019: лишние пробелы вокруг запятой схлопываются."""
    writer = BookWriter()

    key = writer._normalize_string("Иванов , Иван ", "author")

    assert key == "ИВАНОВ ИВАН"
    assert "," not in key


@pytest.mark.django_db
def test_normalize_string_reorder_no_comma(db):
    """ADR-019: без запятой — фамилия последней, перестановка."""
    writer = BookWriter()

    # «Иванов Иван» — перестановка: фамилия последней → ставим первой
    key = writer._normalize_string("Иванов Иван", "author")

    assert key == "ИВАН ИВАНОВ"
    assert "," not in key


@pytest.mark.django_db
def test_normalize_string_with_comma_no_reorder(db):
    """ADR-019: с запятой — порядок сохраняется (фамилия первой)."""
    writer = BookWriter()

    # «Иванов, Иван» — фамилия первой, запятая → пробел
    key = writer._normalize_string("Иванов, Иван", "author")

    assert key == "ИВАНОВ ИВАН"
    assert "," not in key


@pytest.mark.django_db
def test_resolve_author_fallback_search_key(db):
    """ADR-019: ключ search_full_name без запятых (фолбэк _normalize_string).

    Проверяет acceptance-критерий: сплит по ВСЕМ запятым в фолбэке.
    Вход — Author DTO без структурных полей (имя с запятыми приходит в raw),
    так как BookMetadata.authors типизирован Sequence[Author].
    """
    writer = BookWriter()

    catalog = Catalog.objects.create(path="/lib", cat_size=100)
    file_spec = FileSpec(
        path="/lib",
        filename="t.fb2",
        rel_path="books/t.fb2",
        extension="fb2",
        file_size=1024,
    )

    # Author без структурных полей — имя с запятыми в raw,
    # full_name = raw → ключ вычисляется фолбэком _normalize_string
    meta = BookMetadata(
        title="Test",
        authors=[AuthorDTO(raw="Белавина,Нонна,Сергеевна")],
    )

    outcome = writer.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)

    assert outcome.created is True
    assert Book.objects.count() == 1
    assert Author.objects.count() == 1

    author = Author.objects.first()
    assert author is not None

    # search_full_name — сплит по всем запятым, запятых нет
    assert "," not in author.search_full_name
    assert author.search_full_name == "БЕЛАВИНА НОННА СЕРГЕЕВНА"
