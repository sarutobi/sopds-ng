"""Characterization-тест production-пути parse_mobi на robin_cook.mobi.

DEBT-BT-24, шаг 2.1 (ADR-018): legacy-класс Mobipocket (book_tools.format.mobi)
удалён. Тест переведён с Mobipocket-equivalence на characterization
production-пути parse_mobi на РЕАЛЬНОМ фикстуре robin_cook.mobi.

Проверяемые поля (зафиксированы фактические значения parse_mobi):
- title: «Vector»
- авторы: [«Robin Cook»] (дословно, без разбиения — как в источнике)
- genres: [] (в фикстуре subject пуст)
- docdate: «2011-11-20» (modificationDate из MOBI-заголовка)

Комплемент к mock-тестам tests/unit/book_tools/test_mobi_authors.py:
этот тест проверяет production-парсинг на реальном файле,
mock-тесты проверяют логику извлечения авторов на мок-BookMobi.
"""

import os

import pytest

from book_tools.services import parse_mobi
from tests.helpers import read_file_as_iobytes


@pytest.mark.parametrize(
    "book",
    [
        "robin_cook.mobi",
    ],
)
def test_mobi_parser(test_rootlib, book) -> None:
    """MOBI-парсинг через production-путь parse_mobi (characterization).

    robin_cook.mobi: автор «Robin Cook» (дословно, без разбиения),
    жанры пустые, docdate «2011-11-20».
    """
    file = read_file_as_iobytes(os.path.join(test_rootlib, book))
    meta = parse_mobi(file, book)

    # Фиксация значений (characterization / pinned)
    assert meta.title == "Vector"
    assert len(meta.authors) == 1
    assert meta.authors[0].full_name == "Robin Cook"
    assert meta.genres == []
    assert meta.docdate == "2011-11-20"
