"""Интеграционные тесты формата поисковых полей после сохранения книги.

Проверяют, что при ``save_book`` в БД попадает:
- ``Author.full_name`` — чистое имя в исходном порядке;
- ``Author.search_full_name`` — канон ``"ФАМИЛИЯ ИМЯ"`` (UPPER, пробел, без запятой);
- ``Series.search_ser`` — UPPER;
- дедупликация авторов по ``search_full_name`` (один Author на разные регистры/форматы);
- поиск ``search_authors`` / ``search_series`` находит сохранённые записи.
"""

import pytest

from book_tools.dto import Author as AuthorDTO
from book_tools.dto import BookMetadata
from book_tools.dto import Series as SeriesDTO
from opds_catalog.models import Author, Book, Catalog, Series
from opds_catalog.services import SearchType
from opds_catalog.services.authors_services import search_authors
from opds_catalog.services.book_writer import BookWriter, FileSpec
from opds_catalog.services.series_services import search_series


@pytest.fixture
def catalog() -> Catalog:
    """Каталог для сохранения книг."""
    return Catalog.objects.create(parent=None, cat_name=".", path=".", cat_type=0)


@pytest.fixture
def writer() -> BookWriter:
    """Свежий ``BookWriter`` без прогрева."""
    return BookWriter()


def _file_spec(name: str) -> FileSpec:
    """``FileSpec`` с уникальным (path, filename) для каждой книги."""
    return FileSpec(
        path="/lib",
        filename=name,
        rel_path=f"books/{name}",
        extension="fb2",
        file_size=1024,
    )


@pytest.mark.django_db
def test_save_book_author_fields(catalog, writer):
    """``save_book`` с автором: full_name — чистое, search_full_name — канон."""
    meta = BookMetadata(
        title="Тест",
        authors=[AuthorDTO(raw="Иван Иванов")],
    )
    writer.save_book(meta, file=_file_spec("a1.fb2"), catalog=catalog, cat_type=0)

    author = Author.objects.get()
    # ADR-019: raw-only → full_name = raw
    assert author.full_name == "Иван Иванов"
    assert author.search_full_name == "ИВАНОВ ИВАН"


@pytest.mark.django_db
def test_save_book_series_upper(catalog, writer):
    """``save_book`` с серией: search_ser хранится в UPPER."""
    meta = BookMetadata(
        title="Тест",
        series=[SeriesDTO(name="My Series!", series_no=1)],
    )
    writer.save_book(meta, file=_file_spec("s1.fb2"), catalog=catalog, cat_type=0)

    series = Series.objects.get()
    assert series.search_ser == "MY SERIES"


@pytest.mark.django_db
def test_no_duplicate_author_same_name_variants(catalog, writer):
    """Две книги с тем же автором в разных форматах → ровно один Author.

    «Иван Иванов» (raw-only) и «Иванов, Иван» (структура) нормализуются
    в один ключ ``ИВАНОВ ИВАН``; lookup по ``search_full_name`` не создаёт дубля.
    ADR-019: оба варианта дают один Author в БД.
    """
    writer.save_book(
        BookMetadata(title="К1", authors=[AuthorDTO(raw="Иван Иванов")]),
        file=_file_spec("d1.fb2"),
        catalog=catalog,
        cat_type=0,
    )
    writer.save_book(
        BookMetadata(title="К2", authors=[AuthorDTO(raw="Иванов, Иван")]),
        file=_file_spec("d2.fb2"),
        catalog=catalog,
        cat_type=0,
    )

    assert Author.objects.count() == 1
    author = Author.objects.get()
    assert author.search_full_name == "ИВАНОВ ИВАН"
    # Обе книги связаны с единственным автором
    assert Book.objects.filter(authors=author).count() == 2


@pytest.mark.django_db
def test_search_authors_finds_saved(catalog, writer):
    """Поиск ``search_authors`` находит сохранённого автора (все режимы)."""
    writer.save_book(
        BookMetadata(title="Т", authors=[AuthorDTO(raw="Иван Иванов")]),
        file=_file_spec("srch_a.fb2"),
        catalog=catalog,
        cat_type=0,
    )

    # contains / startswith / exact — все должны вернуть автора
    for st in (
        SearchType.BY_SUBSTRING,
        SearchType.BY_START_WITH,
        SearchType.BY_EXACT_MATCH,
    ):
        found = list(search_authors(st, "ИВАНОВ ИВАН"))
        assert len(found) == 1
        assert found[0].search_full_name == "ИВАНОВ ИВАН"


@pytest.mark.django_db
def test_search_series_finds_saved(catalog, writer):
    """Поиск ``search_series`` находит сохранённую серию (все режимы)."""
    writer.save_book(
        BookMetadata(title="Т", series=[SeriesDTO(name="My Series!", series_no=1)]),
        file=_file_spec("srch_s.fb2"),
        catalog=catalog,
        cat_type=0,
    )

    for st in ("m", "b", "e"):
        found = list(search_series(st, "MY SERIES"))
        assert len(found) == 1
        assert found[0].search_ser == "MY SERIES"
