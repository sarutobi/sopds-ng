import pytest

from book_tools.dto import Author
from book_tools.format.parsers import EbookMetaParser, EpubParser


@pytest.fixture(scope="module")
def parsed_epub(epub_parser) -> EbookMetaParser:
    epub_parser.parse()
    return epub_parser


class TestEpubParserValidation:
    """тесты валидации книги парсером epub"""

    def test_valid_epub(self, epub_parser) -> None:
        assert epub_parser.validate()

    def test_invalid_epub(self, invalid_epub) -> None:
        parser = EpubParser(invalid_epub)
        assert not parser.validate()


class TestEpubParserValues(object):
    """Тесты извлечения данных книги парсером epub"""

    def test_title(self, parsed_epub) -> None:
        """Тест извлечения заголовка"""
        expected = "У меня девять жизней (шф (продолжатели))"
        assert parsed_epub.title == expected

    def test_authors(self, parsed_epub) -> None:
        """Тест извлечения авторов.

        EpubParser.authors нормализует текст creator через normalize_string
        (схлопывание повторных пробелов, как legacy-нормализация авторов):
        «Александр  Мирер» → «Александр Мирер» (одинарный пробел).

        ADR-019: без запятой → raw-only (raw=строка, full_name из raw).
        """
        expected = [
            Author(raw="Александр Мирер"),
        ]
        assert parsed_epub.authors == expected

    def test_tags(self, parsed_epub) -> None:
        """Тест извлечения жанров"""
        expected = [
            "sf",
        ]
        assert parsed_epub.tags == expected

    def test_language_code(self, parsed_epub) -> None:
        """Тест извлечения кода языка"""
        expected = "ru"
        assert parsed_epub.language_code == expected

    def test_series_info(self, parsed_epub) -> None:
        """Тест извлечения информации о книжной серии.

        Серия без calibre:series_index извлекается с номером 0 (как legacy):
        на mirer.epub → ("ШФ (продолжатели)", 0).
        """
        expected = ("ШФ (продолжатели)", 0)
        assert parsed_epub.series_info == expected

    def test_docdate(self, parsed_epub) -> None:
        """Тест извлечения информации о дате публикации"""
        expected = "2015"
        assert parsed_epub.docdate == expected

    def test_description(self, parsed_epub) -> None:
        """Тест извлечения аннотации к книге"""
        expected = 28
        assert len(parsed_epub.description) == expected

    def test_cover(self, parsed_epub) -> None:
        """Тест извлечения аннотации к книге"""
        expected = 41886
        assert len(parsed_epub.extract_cover()) == expected
