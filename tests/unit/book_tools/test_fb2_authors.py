"""Юнит-тесты FB2-парсера: structured author data из XML.

Покрывает REQ-UM-02 (design.md §2.2):
- Чтение fb:first-name/middle-name/last-name/initials
- full_name = «Имя Отчество Фамилия» (склейка непустых частей)
- Только initials → автор БОЛЬШЕ не отбрасывается (full_name = initials)
- Ни имени, ни initials → запись не создаётся
- last_name — как в источнике, без повторного разбивания (R-1 «Иванов, Иван»)
- Дедупликация точных дублей (первое вхождение), порядок как в источнике
"""

import io

import pytest

from book_tools.dto import Author
from book_tools.format.parsers import FB2

FB2_NS = "http://www.gribuser.ru/xml/fictionbook/2.0"


def _make_fb2(authors_xml: str) -> bytes:
    """Создаёт минимальный FB2 с произвольными тегами <author>."""
    return (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<FictionBook xmlns="{FB2_NS}">'
        f"<description><title-info>"
        f"<book-title>Test Book</book-title>"
        f"{authors_xml}"
        f"</title-info></description>"
        f"<body><section><p>text</p></section></body>"
        f"</FictionBook>"
    ).encode("utf-8")


class TestFB2AuthorStructuredData:
    """Тесты структурированных данных автора из FB2 XML."""

    def test_read_first_middle_last_name(self):
        """Чтение first-name/middle-name/last-name → full_name «Фамилия Имя Отчество» (ADR-019)."""
        xml = """
            <author>
                <first-name>Иван</first-name>
                <middle-name>Иванович</middle-name>
                <last-name>Петров</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович"
        assert author.last_name == "Петров"
        assert (
            author.full_name == "Петров Иван Иванович"
        )  # было: "Иван Иванович Петров"

    def test_read_initials_only(self):
        """Только initials → автор БОЛЬШЕ не отбрасывается, full_name = initials."""
        xml = """
            <author>
                <initials>И.О.</initials>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.initials == "И.О."
        assert author.full_name == "И.О."
        assert author.first_name == ""
        assert author.last_name == ""

    def test_no_name_no_initials_skip(self):
        """Ни имени, ни initials → запись не создаётся."""
        xml = """
            <author>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 0

    def test_last_name_no_resplit(self):
        """last_name — как в источнике, без повторного разбивания (R-1 «Иванов, Иван»).

        ADR-019: запятые внутри части full_name очищаются.
        """
        xml = """
            <author>
                <last-name>Иванов, Иван</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.last_name == "Иванов, Иван"
        # full_name: запятая внутри части удалена → "Иванов Иван"
        assert author.full_name == "Иванов Иван"  # было: "Иванов, Иван"

    def test_deduplication_exact_duplicates(self):
        """Дедупликация точных дублей: первое вхождение, порядок как в источнике.

        ADR-019: full_name генерируется как «Фамилия Имя».
        """
        xml = """
            <author>
                <first-name>Иван</first-name>
                <last-name>Петров</last-name>
            </author>
            <author>
                <first-name>Иван</first-name>
                <last-name>Петров</last-name>
            </author>
            <author>
                <first-name>Мария</first-name>
                <last-name>Сидорова</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 2
        assert parser.authors[0].full_name == "Петров Иван"  # было: "Иван Петров"
        assert parser.authors[1].full_name == "Сидорова Мария"  # было: "Мария Сидорова"

    def test_order_preserved(self):
        """Порядок авторов как в источнике (ADR-019: full_name = «Фамилия Имя»)."""
        xml = """
            <author>
                <first-name>Первый</first-name>
                <last-name>Автор</last-name>
            </author>
            <author>
                <first-name>Второй</first-name>
                <last-name>Автор</last-name>
            </author>
            <author>
                <first-name>Третий</first-name>
                <last-name>Автор</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 3
        assert parser.authors[0].full_name == "Автор Первый"  # было: "Первый Автор"
        assert parser.authors[1].full_name == "Автор Второй"
        assert parser.authors[2].full_name == "Автор Третий"

    def test_initials_with_name(self):
        """Initials + name → full_name из структуры (ADR-019, priority: структура)."""
        xml = """
            <author>
                <first-name>Иван</first-name>
                <last-name>Петров</last-name>
                <initials>И.П.</initials>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.first_name == "Иван"
        assert author.last_name == "Петров"
        assert author.initials == "И.П."
        # ADR-019: full_name = «Фамилия Имя» (структура приоритетна)
        assert author.full_name == "Петров Иван"  # было: "Иван Петров"

    def test_only_first_name(self):
        """Только first-name → full_name = first_name."""
        xml = """
            <author>
                <first-name>Иван</first-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.first_name == "Иван"
        assert author.last_name == ""
        assert author.full_name == "Иван"

    def test_only_last_name(self):
        """Только last-name → full_name = last_name."""
        xml = """
            <author>
                <last-name>Петров</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.first_name == ""
        assert author.last_name == "Петров"
        assert author.full_name == "Петров"

    def test_trim_whitespace(self):
        """Значения обрезаются по краям (trim), full_name — генерация (ADR-019)."""
        xml = """
            <author>
                <first-name>  Иван  </first-name>
                <middle-name>  Иванович  </middle-name>
                <last-name>  Петров  </last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        author = parser.authors[0]
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович"
        assert author.last_name == "Петров"
        assert (
            author.full_name == "Петров Иван Иванович"
        )  # было: "Иван Иванович Петров"

    def test_empty_author_no_tags(self):
        """Пустой тег <author></author> → запись не создаётся."""
        xml = """
            <author></author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 0

    def test_whitespace_only_tags_skip(self):
        """Теги с пробелами только → запись не создаётся."""
        xml = """
            <author>
                <first-name>   </first-name>
                <last-name>   </last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 0

    def test_initials_deduplication(self):
        """Дедупликация работает и для initials-only авторов."""
        xml = """
            <author>
                <initials>И.О.</initials>
            </author>
            <author>
                <initials>И.О.</initials>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 1
        assert parser.authors[0].initials == "И.О."

    def test_mixed_authors_order_and_dedup(self):
        """Смешанные авторы: порядок + дедупликация (ADR-019: full_name = «Фамилия Имя»)."""
        xml = """
            <author>
                <first-name>Иван</first-name>
                <last-name>Петров</last-name>
            </author>
            <author>
                <initials>М.С.</initials>
            </author>
            <author>
                <first-name>Иван</first-name>
                <last-name>Петров</last-name>
            </author>
            <author>
                <first-name>Мария</first-name>
                <last-name>Сидорова</last-name>
            </author>
        """
        parser = FB2(io.BytesIO(_make_fb2(xml)))
        assert len(parser.authors) == 3
        assert parser.authors[0].full_name == "Петров Иван"  # было: "Иван Петров"
        assert parser.authors[1].full_name == "М.С."
        assert parser.authors[2].full_name == "Сидорова Мария"  # было: "Мария Сидорова"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
