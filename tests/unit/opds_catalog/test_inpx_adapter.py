"""Юнит-тесты INPX-адаптера (REQ-UM-05).

Покрывает правила design.md §2.5 для ``to_book_metadata``:
- «Фамилия, Имя, Отч.» → last_name / first_name / middle_name
- «Фамилия, Имя» → first_name, middle пустой
- Без запятой → только full_name
- Пустое / из пробелов значение → автор не создаётся
- Несколько значений в AUTHOR-списке → отдельные объекты Author
"""

from book_tools.dto import BookMetadata
from opds_catalog.inpx_parser import (
    sAuthor,
    sDate,
    sGenre,
    sLang,
    sSeries,
    sSerNo,
    sTitle,
)
from opds_catalog.services.inpx_adapter import to_book_metadata


def _raw(authors: list[str] | None = None) -> dict:
    """Минимальный словарь сырых данных INPX (как из Inpx.parse)."""
    data = {
        sTitle: "Test Book",
        sGenre: [],
        sSeries: [],
        sSerNo: "0",
        sDate: "",
        sLang: "ru",
    }
    if authors is not None:
        data[sAuthor] = authors
    return data


class TestInpxAdapterAuthors:
    """Правила разбора авторов (REQ-UM-05)."""

    def test_returns_unified_dto(self):
        """to_book_metadata возвращает единый book_tools.dto.BookMetadata."""
        meta = to_book_metadata(_raw(["Иванов, Иван"]), "book.zip")

        assert isinstance(meta, BookMetadata)

    def test_structured_last_first_middle(self):
        """«Фам, Имя, Отч.» → last/first/middle, full_name — исходная строка."""
        meta = to_book_metadata(_raw(["Иванов, Иван, Иванович"]), "book.zip")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович"
        assert author.full_name == "Иванов, Иван, Иванович"

    def test_structured_last_first(self):
        """«Фам, Имя» → last/first, middle пустой."""
        meta = to_book_metadata(_raw(["Иванов, Иван"]), "book.zip")

        author = meta.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == ""
        assert author.full_name == "Иванов, Иван"

    def test_multiple_commas_middle_joined(self):
        """Более двух частей → middle_name объединяется пробелом."""
        meta = to_book_metadata(_raw(["Петров, Алексей, Николаевич, фон"]), "book.zip")

        author = meta.authors[0]
        assert author.last_name == "Петров"
        assert author.first_name == "Алексей"
        assert author.middle_name == "Николаевич фон"

    def test_no_comma_full_name_only(self):
        """Без запятой → только full_name (структурные поля пусты)."""
        meta = to_book_metadata(_raw(["Иванов Иван"]), "book.zip")

        author = meta.authors[0]
        assert author.full_name == "Иванов Иван"
        assert author.last_name == ""
        assert author.first_name == ""
        assert author.middle_name == ""

    def test_single_word_full_name_only(self):
        """Одно слово (без запятой) → только full_name."""
        meta = to_book_metadata(_raw(["Пушкин"]), "book.zip")

        author = meta.authors[0]
        assert author.full_name == "Пушкин"
        assert author.last_name == ""

    def test_empty_value_skipped(self):
        """Пустая строка → автор не создаётся."""
        meta = to_book_metadata(_raw([""]), "book.zip")

        assert meta.authors == []

    def test_whitespace_only_skipped(self):
        """Строка из пробелов → автор не создаётся."""
        meta = to_book_metadata(_raw(["   "]), "book.zip")

        assert meta.authors == []

    def test_empty_list_no_authors(self):
        """Пустой список авторов → записей нет."""
        meta = to_book_metadata(_raw([]), "book.zip")

        assert meta.authors == []

    def test_missing_key_no_authors(self):
        """Отсутствие AUTHOR-ключа → записей нет (текущее поведение)."""
        meta = to_book_metadata(_raw(None), "book.zip")

        assert meta.authors == []

    def test_multiple_values_separate_authors(self):
        """Несколько значений в AUTHOR-списке → отдельные объекты Author."""
        meta = to_book_metadata(_raw(["Иванов, Иван", "Петров Пётр"]), "book.zip")

        assert len(meta.authors) == 2
        assert meta.authors[0].last_name == "Иванов"
        assert meta.authors[0].first_name == "Иван"
        assert meta.authors[0].full_name == "Иванов, Иван"
        assert meta.authors[1].full_name == "Петров Пётр"
        assert meta.authors[1].last_name == ""

    def test_mixed_formats(self):
        """Смешанный формат: каждое значение разбирается независимо."""
        meta = to_book_metadata(
            _raw(["Иванов, Иван, Иванович", "   ", "Сидорова"]), "book.zip"
        )

        assert len(meta.authors) == 2
        assert (
            meta.authors[0].last_name,
            meta.authors[0].first_name,
            meta.authors[0].middle_name,
        ) == ("Иванов", "Иван", "Иванович")
        assert meta.authors[1].full_name == "Сидорова"

    def test_other_fields_unchanged(self):
        """Остальные поля DTO — маппинг без изменений."""
        meta = to_book_metadata(
            _raw(["Иванов, Иван"])
            | {
                sTitle: "  Title  ",
                sGenre: ["  Фантастика ", ""],
                sSeries: ["Война и мир"],
                sSerNo: "3",
                sDate: "  2020-01-01  ",
                sLang: "  en  ",
            },
            "book.zip",
        )

        assert meta.title == "Title"
        assert meta.genres == ["Фантастика"]
        assert len(meta.series) == 1
        assert meta.series[0].name == "Война и мир"
        assert meta.series[0].series_no == 3
        assert meta.docdate == "2020-01-01"
        assert meta.lang == "en"
        assert meta.annotation == ""
