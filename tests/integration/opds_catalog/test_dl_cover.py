"""Тесты выгрузки обложек не-FB2-книг через view dl.Cover (DEBT-CAT-49).

Регрессия после ADR-017: create_bookfile возвращает BookMetadata без
extract_cover_memory — проглоченный AttributeError приводил к image=None
(обложка не-FB2 не отдавалась). Тесты фиксируют поведение view на фикстурах
реальных книг из tests/data.
"""

import pytest
from django.urls import reverse

from opds_catalog import constants
from opds_catalog.models import Book

pytestmark = [pytest.mark.django_db]


def _create_book(catalog, filename: str, format_: str) -> Book:
    """Создаёт книгу (CAT_NORMAL) с файлом из тестовой библиотеки."""
    book = Book(
        filename=filename,
        path=".",
        format=format_,
        catalog=catalog,
        cat_type=constants.CAT_NORMAL,
        search_title=filename,
    )
    book.save()
    return book


@pytest.fixture
def epub_book_record(fake_sopds_root_lib, catalog) -> Book:
    """Книга EPUB (mirer.epub) в тестовой библиотеке."""
    return _create_book(catalog, "mirer.epub", "epub")


@pytest.fixture
def mobi_book_record(fake_sopds_root_lib, catalog) -> Book:
    """Книга MOBI (robin_cook.mobi) в тестовой библиотеке."""
    return _create_book(catalog, "robin_cook.mobi", "mobi")


def test_epub_cover_returned(fake_sopds_root_lib, catalog, epub_book_record, client):
    """Обложка EPUB отдаётся байтами через view Cover (не-FB2 ветка)."""
    url = reverse("opds:cover", args=(epub_book_record.id,))
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"
    assert (
        len(response.content) == 41886
    )  # обложка mirer.epub (EpubParser.extract_cover)


def test_mobi_cover_returned(fake_sopds_root_lib, catalog, mobi_book_record, client):
    """Обложка MOBI отдаётся байтами через view Cover (не-FB2 ветка)."""
    url = reverse("opds:cover", args=(mobi_book_record.id,))
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"
    assert (
        len(response.content) == 37293
    )  # обложка robin_cook.mobi (BookMobi.unpackMobiCover)


def test_epub_thumbnail_created(fake_sopds_root_lib, catalog, epub_book_record, client):
    """Thumbnail EPUB-книги создаётся (обложка присутствует, не заглушка)."""
    url = reverse("opds:thumb", args=(epub_book_record.id,))
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"
    assert len(response.content) > 0
