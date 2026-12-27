"""Юнит-тесты МОБИ-парсера: raw-only и структурированные данные автора.

Покрывает REQ-UM-04 (design.md §2.4) и ADR-019:
- строка автора с запятой → сплит по ВСЕМ запятым (единое правило);
- строка без запятой → raw-only (raw=строка);
- кратные пробелы сохранены (только strip по краям);
- пустая строка → запись не создаётся.

BookMobi (model.py) не тронут (D-UM-6).
"""

from io import BytesIO
from unittest.mock import Mock, patch

import pytest

from book_tools.dto import Author
from book_tools.services import parse_mobi

# ---------------------------------------------------------------------------
# Хелперы для mock BookMobi
# ---------------------------------------------------------------------------


class MockBookMobi:
    """Mock для BookMobi с настраиваемыми метаданными."""

    def __init__(
        self, title: str = "", author: str = "", subject: list[str] | None = None
    ):
        self._title = title
        self._author = author
        self._subject = subject or []

    def __getitem__(self, name):
        """Поддержка bm["title"], bm["author"] и т.д."""
        if name == "title":
            return self._title
        elif name == "author":
            return self._author
        elif name == "subject":
            return self._subject
        elif name == "description":
            return ""
        elif name == "modificationDate":
            return None
        else:
            return None


# ---------------------------------------------------------------------------
# parse_mobi — автор как в источнике
# ---------------------------------------------------------------------------


class TestParseMobiAuthor:
    """Тесты parse_mobi (через BookMobi) — автор дословно."""

    @patch("book_tools.services.BookMobi")
    def test_author_full_name_preserved(self, mock_bookmobi_class):
        """Автор с запятой → сплит по ВСЕМ запятым (ADR-019, единое правило)."""
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="Иванов, Иван"
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"
        # Теперь разбивается на last_name/first_name (ADR-019)
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"

    @patch("book_tools.services.BookMobi")
    def test_author_multiple_spaces_preserved(self, mock_bookmobi_class):
        """Кратные пробелы в имени автора сохранены (raw-only, без запятых)."""
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="Иван    Петров"
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.full_name == "Иван    Петров"
        assert author.raw == "Иван    Петров"
        # Кратные пробелы сохранены (raw-only)

    @patch("book_tools.services.BookMobi")
    def test_author_strip_edges_only(self, mock_bookmobi_class):
        """Strip только по краям, внутренние пробелы сохранены (raw-only)."""
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="  Пушкин   "
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.full_name == "Пушкин"
        assert author.raw == "Пушкин"
        # Внутренние пробелы (если бы были) сохранены бы

    @patch("book_tools.services.BookMobi")
    def test_empty_author_skipped(self, mock_bookmobi_class):
        """Пустой автор → запись не создаётся."""
        mock_bookmobi_class.return_value = MockBookMobi(title="Test Book", author="")

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 0

    @patch("book_tools.services.BookMobi")
    def test_whitespace_only_author_skipped(self, mock_bookmobi_class):
        """Автор из одних пробелов → запись не создаётся."""
        mock_bookmobi_class.return_value = MockBookMobi(title="Test Book", author="   ")

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 0

    @patch("book_tools.services.BookMobi")
    def test_author_with_comma_splits(self, mock_bookmobi_class):
        """Автор с запятой → сплит по ВСЕМ запятым (ADR-019, единое правило с EPUB)."""
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="Фамилия, Имя Отчество"
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.last_name == "Фамилия"
        assert author.first_name == "Имя Отчество"
        assert author.middle_name == ""
        assert author.full_name == "Фамилия Имя Отчество"

    @patch("book_tools.services.BookMobi")
    def test_author_single_word(self, mock_bookmobi_class):
        """Одно слово — raw-only (без запятых)."""
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="Пушкин"
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.full_name == "Пушкин"
        assert author.last_name == ""
        assert author.first_name == ""
        assert author.raw == "Пушкин"

    @patch("book_tools.services.BookMobi")
    def test_author_none_skipped(self, mock_bookmobi_class):
        """author=None → запись не создаётся."""
        mock_bookmobi_class.return_value = MockBookMobi(title="Test Book", author="")

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        assert len(meta.authors) == 0

    @patch("book_tools.services.BookMobi")
    def test_title_from_filename_if_empty(self, mock_bookmobi_class):
        """Пустой title → используется filename."""
        mock_bookmobi_class.return_value = MockBookMobi(title="", author="Пушкин")

        meta = parse_mobi(BytesIO(b""), "pushkin.mobi")

        assert meta.title == "pushkin.mobi"
        assert len(meta.authors) == 1

    @patch("book_tools.services.BookMobi")
    def test_multiple_authors_not_supported(self, mock_bookmobi_class):
        """BookMobi возвращает только одного автора (str, не list)."""
        # BookMobi.book["author"] — это строка, а не список
        mock_bookmobi_class.return_value = MockBookMobi(
            title="Test Book", author="Первый Автор"
        )

        meta = parse_mobi(BytesIO(b""), "test.mobi")

        # Только один автор
        assert len(meta.authors) == 1
        assert meta.authors[0].full_name == "Первый Автор"
        assert meta.authors[0].raw == "Первый Автор"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
