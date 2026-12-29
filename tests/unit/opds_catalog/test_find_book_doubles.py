"""Юнит-тесты для find_book_doubles в book_services."""

from __future__ import annotations

import pytest

from opds_catalog.models import Author, Book, Catalog, bauthor
from opds_catalog.services.book_services import find_book_doubles

pytestmark = pytest.mark.django_db


@pytest.fixture
def root_catalog(db):
    """Корневой каталог для тестов."""
    return Catalog.objects.create(cat_name="root", path="/root")


def _make_book(
    title: str,
    lang: str = "ru",
    author_names: list[str] | None = None,
    catalog: Catalog | None = None,
) -> Book:
    """Создаёт книгу с указанными параметрами."""
    if catalog is None:
        catalog = Catalog.objects.create(cat_name="root", path="/root")
    book = Book.objects.create(
        title=title,
        search_title=title.upper(),
        lang=lang,
        catalog=catalog,
        filename=f"{title}.fb2",
        path=f"/root/{title}.fb2",
        docdate="2020-01-01",
    )
    if author_names:
        for name in author_names:
            author = Author.objects.create(
                full_name=name, search_full_name=name.upper()
            )
            bauthor.objects.create(book=book, author=author)
    return book


class TestFindBookDoubles:
    """Тесты для find_book_doubles."""

    def test_original_book_first(self, root_catalog):
        """find_book_doubles отдаёт исходную книгу первой."""
        # Создаём исходную книгу и её дубликаты
        b1 = _make_book("Война и мир", author_names=["Толстой"], catalog=root_catalog)
        b2 = _make_book("Война и мир", author_names=["Толстой"], catalog=root_catalog)
        b3 = _make_book("Война и мир", author_names=["Толстой"], catalog=root_catalog)

        # Вызываем find_book_doubles
        result = find_book_doubles(False, str(b1.id))

        # Проверяем, что исходная книга первая
        result_list = list(result)
        assert len(result_list) == 3
        assert result_list[0].id == b1.id
        # Остальные книги должны быть в порядке возрастания id
        assert result_list[1].id == b2.id
        assert result_list[2].id == b3.id

    def test_single_book_no_doubles(self, root_catalog):
        """Если дублей нет, возвращается только исходная книга."""
        b1 = _make_book("Уникальная книга", catalog=root_catalog)

        result = find_book_doubles(False, str(b1.id))

        result_list = list(result)
        assert len(result_list) == 1
        assert result_list[0].id == b1.id

    def test_nonexistent_book_returns_empty(self):
        """Несуществующий book_id возвращает пустой QuerySet."""
        result = find_book_doubles(False, "99999")

        assert result.count() == 0
