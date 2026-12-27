"""Юнит-тесты EPUB-парсеров: структурированные данные автора.

Покрывает REQ-UM-03 (design.md §2.3) и ADR-019:
- строка с запятой → сплит по ВСЕМ запятым → last/first/middle;
- строка без запятой → raw-only (raw=строка);
- пустая строка → пустой Author (пропуск вызывающей стороной);
- точные дубликаты → исключаются, порядок как в источнике.

Обе EPUB-реализации: parse_epub (через EpubParser, ADR-018) и EpubParser.authors.
"""

import zipfile
from io import BytesIO

import pytest

from book_tools.format.parsers import EpubParser, split_author_name
from book_tools.services import parse_epub

# ---------------------------------------------------------------------------
# Хелперы для сборки минимальных EPUB
# ---------------------------------------------------------------------------


def _make_epub(creator_xml: str) -> bytes:
    """Создаёт минимальный EPUB с произвольными тегами <dc:creator>."""
    container = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<container version="1.0" '
        b'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<rootfiles><rootfile full-path="content.opf" '
        b'media-type="application/oebps-package+xml"/></rootfiles>'
        b"</container>"
    )
    opf = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<package version="2.0" unique-identifier="id" '
        b'xmlns="http://www.idpf.org/2007/opf">'
        b'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        b'xmlns:opf="http://www.idpf.org/2007/opf">'
        b"<dc:title>Test Book</dc:title>" + creator_xml.encode("utf-8") + b"</metadata>"
        b'<manifest><item id="c" href="c.xhtml" '
        b'media-type="application/xhtml+xml"/></manifest>'
        b'<spine><itemref idref="c"/></spine>'
        b"</package>"
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("content.opf", opf)
        zf.writestr("c.xhtml", b"<html><body/></html>")
    buf.seek(0)
    return buf.getvalue()


def _creator_block(creators: list[tuple[str, str]]) -> str:
    """Собирает XML-блок <dc:creator> из списка (текст, role)."""
    parts = []
    for text, role in creators:
        role_attr = f' opf:role="{role}"' if role else ""
        parts.append(f"<dc:creator{role_attr}>{text}</dc:creator>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# Хелпер split_author_name — базовые правила
# ---------------------------------------------------------------------------


class TestSplitAuthorName:
    """Тесты хелпера split_author_name (алиас parse_author_name, ADR-019)."""

    def test_comma_splits_last_first(self):
        """«Фамилия, Имя» → last_name/first_name, full_name — генерация."""
        author = split_author_name("Иванов, Иван")
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"
        assert author.middle_name == ""
        assert author.initials == ""
        assert author.raw == ""

    def test_comma_multiple_parts(self):
        """«Фамилия, Имя Отчество» → сплит по запятым: parts[1] = "Имя Отчество"."""
        author = split_author_name("Петров, Пётр Первый")
        assert author.last_name == "Петров"
        assert author.first_name == "Пётр Первый"
        assert author.full_name == "Петров Пётр Первый"  # было: "Петров, Пётр Первый"

    def test_no_comma_raw_only(self):
        """Без запятой → raw-only (БЕЗ разбиения по словам)."""
        author = split_author_name("Александр  Мирер")
        assert author.full_name == "Александр  Мирер"
        assert author.first_name == ""
        assert author.last_name == ""
        assert author.raw == "Александр  Мирер"

    def test_no_comma_single_word(self):
        """Без запятой, одно слово → raw-only."""
        author = split_author_name("Пушкин")
        assert author.full_name == "Пушкин"
        assert author.first_name == ""
        assert author.last_name == ""
        assert author.raw == "Пушкин"

    def test_empty_string(self):
        """Пустая строка → пустой Author (пропуск вызывающей стороной)."""
        author = split_author_name("")
        assert author.full_name == ""
        assert author.first_name == ""
        assert author.last_name == ""
        assert author.raw == ""

    def test_trim_whitespace(self):
        """Значения обрезаются по краям (trim), full_name — генерация."""
        author = split_author_name("  Иванов ,  Иван  ")
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.full_name == "Иванов Иван"  # было: "  Иванов ,  Иван  "

    def test_comma_trailing_empty_first(self):
        """«Фамилия,» → last_name = Фамилия, first_name = "", full_name = Фамилия."""
        author = split_author_name("Фамилия,")
        assert author.last_name == "Фамилия"
        assert author.first_name == ""
        assert author.full_name == "Фамилия"


# ---------------------------------------------------------------------------
# EpubParser.authors — реализация через EpubParser
# ---------------------------------------------------------------------------


class TestEpubParserAuthors:
    """Тесты EpubParser.authors (xpath dc:creator[@role='aut'] + fallback)."""

    def test_comma_structured(self):
        """«Фамилия, Имя» → structured Author, full_name — генерация (ADR-019)."""
        data = _make_epub(_creator_block([("Иванов, Иван", "aut")]))
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"

    def test_no_comma_raw_only(self):
        """Без запятой → raw-only."""
        data = _make_epub(_creator_block([("Александр Мирер", "aut")]))
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.full_name == "Александр Мирер"
        assert author.first_name == ""
        assert author.last_name == ""
        assert author.raw == "Александр Мирер"

    def test_empty_creator_skipped(self):
        """Пустой dc:creator → запись не создаётся."""
        data = _make_epub(_creator_block([("", "aut")]))
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 0

    def test_duplicate_creators_deduplicated(self):
        """Точные дубликаты → исключаются."""
        data = _make_epub(
            _creator_block([("Иванов, Иван", "aut"), ("Иванов, Иван", "aut")])
        )
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 1

    def test_order_preserved(self):
        """Порядок авторов как в источнике."""
        data = _make_epub(
            _creator_block(
                [
                    ("Первый, Автор", "aut"),
                    ("Второй, Автор", "aut"),
                    ("Третий, Автор", "aut"),
                ]
            )
        )
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 3
        assert parser.authors[0].full_name == "Первый Автор"  # было: "Первый, Автор"
        assert parser.authors[1].full_name == "Второй Автор"
        assert parser.authors[2].full_name == "Третий Автор"

    def test_role_aut_fallback(self):
        """Без role='aut' — фолбэк на все dc:creator."""
        data = _make_epub(_creator_block([("Иванов, Иван", "")]))
        parser = EpubParser(BytesIO(data))
        parser.parse()
        assert len(parser.authors) == 1
        assert parser.authors[0].last_name == "Иванов"

    def test_role_aut_fallback_all_creators(self):
        """Фолбэк: при отсутствии role в no-namespace извлекаются все dc:creator.

        Текущий xpath ``dc:creator[@role="aut"] | dc:creator[not(@role)]``
        матчит ``@role`` в no-namespace (его нет), поэтому fallback
        ``not(@role)`` забирает все элементы — поведение сохраняется (D-UM-4).
        """
        data = _make_epub(
            _creator_block(
                [
                    ("Автор, Автор", "aut"),
                    ("Contributor", "trl"),
                    ("NoRole", ""),
                ]
            )
        )
        parser = EpubParser(BytesIO(data))
        parser.parse()
        # Все три автора извлечены (fallback not(@role) матчит всё)
        assert len(parser.authors) == 3
        assert parser.authors[0].full_name == "Автор Автор"  # было: "Автор, Автор"
        assert parser.authors[1].full_name == "Contributor"
        assert parser.authors[2].full_name == "NoRole"


# ---------------------------------------------------------------------------
# parse_epub — реализация через EpubParser (services.py, ADR-018)
# ---------------------------------------------------------------------------


class TestParseEpubAuthors:
    """Тесты parse_epub (через EpubParser) — единое правило ADR-019."""

    def test_comma_structured(self):
        """«Фамилия, Имя» → structured Author, full_name — генерация (ADR-019)."""
        data = _make_epub(_creator_block([("Иванов, Иван", "aut")]))
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"

    def test_no_comma_raw_only(self):
        """Без запятой → raw-only."""
        data = _make_epub(_creator_block([("Александр Мирер", "aut")]))
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 1
        author = meta.authors[0]
        assert author.full_name == "Александр Мирер"
        assert author.first_name == ""
        assert author.last_name == ""
        assert author.raw == "Александр Мирер"

    def test_empty_creator_skipped(self):
        """Пустой dc:creator → запись не создаётся."""
        data = _make_epub(_creator_block([("", "aut")]))
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 0

    def test_duplicate_creators_deduplicated(self):
        """Точные дубликаты → исключаются."""
        data = _make_epub(
            _creator_block([("Иванов, Иван", "aut"), ("Иванов, Иван", "aut")])
        )
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 1

    def test_order_preserved(self):
        """Порядок авторов как в источнике."""
        data = _make_epub(
            _creator_block(
                [
                    ("Первый, Автор", "aut"),
                    ("Второй, Автор", "aut"),
                    ("Третий, Автор", "aut"),
                ]
            )
        )
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 3
        assert meta.authors[0].full_name == "Первый Автор"  # было: "Первый, Автор"
        assert meta.authors[1].full_name == "Второй Автор"
        assert meta.authors[2].full_name == "Третий Автор"

    def test_multiple_authors_mixed(self):
        """Смешанные авторы: structured + raw-only."""
        data = _make_epub(
            _creator_block(
                [
                    ("Иванов, Иван", "aut"),
                    ("Пушкин", "aut"),
                ]
            )
        )
        meta = parse_epub(BytesIO(data), "test.epub")
        assert len(meta.authors) == 2
        assert meta.authors[0].last_name == "Иванов"
        assert meta.authors[1].full_name == "Пушкин"
        assert meta.authors[1].last_name == ""
        assert meta.authors[1].raw == "Пушкин"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
