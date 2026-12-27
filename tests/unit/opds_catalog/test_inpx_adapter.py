"""Юнит-тесты INPX-адаптера (REQ-UM-05).

Покрывает правила design.md §2.5 для ``to_book_metadata``:
- «Фамилия, Имя, Отч.» → last_name / first_name / middle_name
- «Фамилия, Имя» → first_name, middle пустой
- Без запятой → только full_name
- Пустое / из пробелов значение → автор не создаётся
- Несколько значений в AUTHOR-списке → отдельные объекты Author
- Разделитель «:» и его сочетание с запятыми — end-to-end через InpxParser

Ожидаемые значения взяты из таблицы design.md §2.5 (спецификация),
а не из поведения реализации.
"""

import pytest

from book_tools.dto import BookMetadata, Series
from opds_catalog.config import constance_config
from opds_catalog.inpx_parser import (
    Inpx,
    sAuthor,
    sDate,
    sGenre,
    sLang,
    sSeries,
    sSerNo,
    sTitle,
)
from opds_catalog.services.inpx_adapter import to_book_metadata
from tests.fixtures.fixture_scanner_data import InpRecord, make_inpx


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
        """«Фам, Имя, Отч.» → last/first/middle, full_name — динамическая генерация (ADR-019)."""
        meta = to_book_metadata(_raw(["Иванов, Иван, Иванович"]), "book.zip")

        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович"
        assert (
            author.full_name == "Иванов Иван Иванович"
        )  # было: "Иванов, Иван, Иванович"

    def test_structured_last_first(self):
        """«Фам, Имя» → last/first, middle пустой, full_name — генерация."""
        meta = to_book_metadata(_raw(["Иванов, Иван"]), "book.zip")

        author = meta.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == ""
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"

    def test_multiple_commas_middle_joined(self):
        """Более двух частей → middle_name объединяется, full_name — генерация (ADR-019)."""
        meta = to_book_metadata(_raw(["Петров, Алексей, Николаевич, фон"]), "book.zip")

        author = meta.authors[0]
        assert author.last_name == "Петров"
        assert author.first_name == "Алексей"
        assert author.middle_name == "Николаевич фон"
        assert author.full_name == "Петров Алексей Николаевич фон"

    def test_structured_raw_empty(self):
        """Structured-случай → raw пустой: BookWriter читает только full_name (ADR-019 §2)."""
        meta = to_book_metadata(_raw(["Иванов, Иван, Иванович"]), "book.zip")

        author = meta.authors[0]
        assert author.raw == ""
        assert author.last_name == "Иванов"
        assert author.full_name == "Иванов Иван Иванович"

    def test_no_comma_full_name_only(self):
        """Без запятой → raw-only: raw=строка, full_name из raw (ADR-019)."""
        meta = to_book_metadata(_raw(["Иванов Иван"]), "book.zip")

        author = meta.authors[0]
        assert author.full_name == "Иванов Иван"
        assert author.last_name == ""
        assert author.first_name == ""
        assert author.middle_name == ""
        assert author.raw == "Иванов Иван"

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
        assert meta.authors[0].full_name == "Иванов Иван"  # было: "Иванов, Иван"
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


def _author_tuple(author) -> tuple[str, str, str, str]:
    """Компактное представление Author: (full, last, first, middle)."""
    return (author.full_name, author.last_name, author.first_name, author.middle_name)


class TestInpxAdapterAuthorMatrix:
    """Матрица разбора AUTHOR (REQ-UM-05, Task 5.2, design.md §2.5).

    Каждый кейс — строка спецификации; ожидания не выведены из реализации.
    """

    @pytest.mark.parametrize(
        "authors_raw, expected",
        [
            # «Фам, Имя, Отч.» → last/first/middle, full_name — динамическая генерация (ADR-019)
            pytest.param(
                ["Иванов, Иван, Иванович"],
                [("Иванов Иван Иванович", "Иванов", "Иван", "Иванович")],
                id="last_first_middle",
            ),
            # «Фам, Имя» → middle пустой
            pytest.param(
                ["Иванов, Иван"],
                [("Иванов Иван", "Иванов", "Иван", "")],
                id="last_first",
            ),
            # Более двух частей → middle_name склеивается пробелом
            pytest.param(
                ["Петров, Алексей, Николаевич, фон"],
                [
                    (
                        "Петров Алексей Николаевич фон",
                        "Петров",
                        "Алексей",
                        "Николаевич фон",
                    )
                ],
                id="four_parts_middle_joined",
            ),
            # Без запятой → только full_name (структурные поля пусты)
            pytest.param(
                ["Иванов Иван"],
                [("Иванов Иван", "", "", "")],
                id="no_comma_two_words",
            ),
            pytest.param(
                ["Пушкин"],
                [("Пушкин", "", "", "")],
                id="single_word",
            ),
            # Пустая строка и строка из пробелов → автор не создаётся
            pytest.param([""], [], id="empty_string"),
            pytest.param(["   "], [], id="whitespace_only"),
            pytest.param(["\t\n  "], [], id="tabs_newlines"),
            # Два и более значения → отдельные Authors
            pytest.param(
                ["Иванов, Иван", "Петров Пётр"],
                [
                    ("Иванов Иван", "Иванов", "Иван", ""),
                    ("Петров Пётр", "", "", ""),
                ],
                id="two_values_mixed_formats",
            ),
            pytest.param(
                ["Иванов, Иван, Иванович", "  ", "Сидорова"],
                [
                    ("Иванов Иван Иванович", "Иванов", "Иван", "Иванович"),
                    ("Сидорова", "", "", ""),
                ],
                id="three_values_with_empty_skipped",
            ),
            # Внешние пробелы обрезаются (конвенция trim)
            pytest.param(
                ["  Пушкин  "],
                [("Пушкин", "", "", "")],
                id="trim_plain",
            ),
            pytest.param(
                ["  Иванов, Иван  "],
                [("Иванов Иван", "Иванов", "Иван", "")],
                id="trim_structured",
            ),
        ],
    )
    def test_author_parsing_matrix(self, authors_raw, expected):
        """Каждый кейс матрицы → ожидаемые поля Author."""
        meta = to_book_metadata(_raw(authors_raw), "book.zip")

        assert [_author_tuple(a) for a in meta.authors] == expected


class TestInpxAdapterOtherFields:
    """Остальные поля BookMetadata — маппинг без изменений (design.md §2.5)."""

    @pytest.mark.parametrize(
        "raw_overrides, expected_title, expected_genres, expected_docdate, expected_lang",
        [
            # Минимальная запись: только AUTHOR — остальные поля по умолчанию
            # (lang — дефолт «ru», design.md §2.1)
            pytest.param(
                {sAuthor: []},
                "",
                [],
                "",
                "ru",
                id="defaults_lang_ru",
            ),
            pytest.param(
                {
                    sAuthor: [],
                    sTitle: "  Book  ",
                    sGenre: [" Фантастика ", "", "  ", "Детектив"],
                    sDate: " 2020-05-01 ",
                    sLang: " en ",
                },
                "Book",
                ["Фантастика", "Детектив"],
                "2020-05-01",
                "en",
                id="trim_and_filter",
            ),
        ],
    )
    def test_scalar_fields_mapping(
        self,
        raw_overrides,
        expected_title,
        expected_genres,
        expected_docdate,
        expected_lang,
    ):
        """title/genres/docdate/lang — trim и фильтрация пустых значений."""
        meta = to_book_metadata(raw_overrides, "book.zip")

        assert meta.title == expected_title
        assert list(meta.genres) == expected_genres
        assert meta.docdate == expected_docdate
        assert meta.lang == expected_lang
        assert meta.annotation == ""

    @pytest.mark.parametrize(
        "series_raw, serno_raw, expected_series",
        [
            pytest.param([], "0", [], id="empty"),
            pytest.param(["  "], "0", [], id="whitespace_skipped"),
            pytest.param(
                ["Война и мир"],
                "3",
                [Series(name="Война и мир", series_no=3)],
                id="valid",
            ),
            pytest.param(
                ["Серия"],
                "abc",
                [Series(name="Серия", series_no=0)],
                id="bad_serno_fallback_zero",
            ),
            pytest.param(
                ["Серия"],
                "",
                [Series(name="Серия", series_no=0)],
                id="empty_serno_fallback_zero",
            ),
        ],
    )
    def test_series_mapping(self, series_raw, serno_raw, expected_series):
        """series/SERNO — номер общий, некорректный или пустой → 0."""
        meta = to_book_metadata(
            _raw([]) | {sSeries: series_raw, sSerNo: serno_raw}, "book.zip"
        )

        assert list(meta.series) == expected_series


@pytest.mark.django_db
class TestInpxAdapterFromRawInpx:
    """End-to-end: InpxParser (разделитель «:») → to_book_metadata.

    design.md §2.5: InpxParser НЕ меняется — AUTHOR уже split по
    ``inpx_itemseparator=":"``. Здесь проверяется вся цепочка на реальной
    строке INP, включая сочетание запятых и «:» (REQ-UM-05).
    """

    @pytest.mark.parametrize(
        "author_field, expected_parsed, expected_authors",
        [
            pytest.param(
                "Иванов, Иван:Петров, Пётр",
                ["Иванов, Иван", "Петров, Пётр"],
                [
                    ("Иванов Иван", "Иванов", "Иван", ""),
                    ("Петров Пётр", "Петров", "Пётр", ""),
                ],
                id="two_structured_via_colon",
            ),
            pytest.param(
                "Фам, Имя, Отч:Пушкин",
                ["Фам, Имя, Отч", "Пушкин"],
                [
                    ("Фам Имя Отч", "Фам", "Имя", "Отч"),
                    ("Пушкин", "", "", ""),
                ],
                id="structured_plus_plain",
            ),
            pytest.param(
                "А:Б:В",
                ["А", "Б", "В"],
                [("А", "", "", ""), ("Б", "", "", ""), ("В", "", "", "")],
                id="three_plain_values",
            ),
            pytest.param(
                "",
                [],
                [],
                id="empty_author_field",
            ),
            pytest.param(
                "Иванов, Иван:",
                ["Иванов, Иван"],
                [("Иванов Иван", "Иванов", "Иван", "")],
                id="trailing_colon_empty_removed",
            ),
            pytest.param(
                "Иванов, Иван:  ",
                ["Иванов, Иван", "  "],
                [("Иванов Иван", "Иванов", "Иван", "")],
                id="whitespace_value_skipped_by_adapter",
            ),
            pytest.param(
                "  Пушкин  :Иванов, Иван",
                ["  Пушкин  ", "Иванов, Иван"],
                [
                    ("Пушкин", "", "", ""),
                    ("Иванов Иван", "Иванов", "Иван", ""),
                ],
                id="trim_inside_colon_chain",
            ),
        ],
    )
    def test_colon_separator_chain(
        self, tmp_path, monkeypatch, author_field, expected_parsed, expected_authors
    ):
        """Строка INP с «:» → парсер режет список → адаптер строит Authors."""
        monkeypatch.setattr(constance_config, "SOPDS_INPX_TEST_ZIP", False)
        monkeypatch.setattr(constance_config, "SOPDS_INPX_TEST_FILES", False)

        inpx_file = tmp_path / "collection.inpx"
        inpx_file.write_bytes(make_inpx([InpRecord(author=[author_field])]))

        captured: list[dict] = []

        def _callback(_inpx_file, _inp_name, meta_data):
            captured.append(meta_data)

        Inpx(str(inpx_file), _callback).parse()

        assert len(captured) == 1, "Запись должна быть обработана ровно один раз"
        # Промежуточный контракт: парсер отдаёт адаптеру список значений
        assert captured[0][sAuthor] == expected_parsed

        meta = to_book_metadata(captured[0], "book.zip")
        assert [_author_tuple(a) for a in meta.authors] == expected_authors
