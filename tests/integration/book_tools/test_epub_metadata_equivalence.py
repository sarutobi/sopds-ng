"""Pinned-тест метаданных: EpubParser на mirer.epub.

DEBT-BT-25, шаг 1.4 (ADR-018): legacy-ветвь EPub удалена. Characterization
тест эквивалентности переведён в регрессионный pinned-тест — метаданные
EpubParser зафиксированы на mirer.epub (title, авторы, жанры, серия, lang,
docdate, annotation).

Проверяемые поля:
- title: «У меня девять жизней (шф (продолжатели))»
- авторы: структурированный Author (dc:creator, роль aut, «Фамилия, Имя» REQ-UM-03)
- жанры: ["sf"]
- серия: («ШФ (продолжатели)», 0) — calibre:series без calibre:series_index
- lang: "ru"
- docdate: "2015"
- annotation: длина 28

EpubParser.authors нормализует текст creator через normalize_string ПЕРЕД
split_author_name: «Александр  Мирер» (двойной пробел в источнике) →
«Александр Мирер» (одинарный пробел). Серия без calibre:series_index
извлекается с номером 0.
"""

import os

import pytest

from book_tools.dto import Author, BookMetadata, Series
from book_tools.format.parsers import EpubParser
from tests.helpers import read_file_as_iobytes


@pytest.fixture(scope="module")
def epub_file(test_rootlib):
    """BytesIO с mirer.epub из test_rootlib."""
    return read_file_as_iobytes(os.path.join(test_rootlib, "mirer.epub"))


def test_metadata_pinned(epub_file):
    """Метаданные EpubParser на mirer.epub зафиксированы (pinned-тест).

    mirer.epub — EPUB с автором «Александр  Мирер» (dc:creator без role,
    двойной пробел в источнике), жанром «sf», языком «ru», docdate «2015»,
    серией «ШФ (продолжатели)» (calibre:series без calibre:series_index).
    """
    parser = EpubParser(epub_file)
    parser.parse()

    series: tuple[Series, ...] = ()
    if parser.series_info:
        series_name, series_index = parser.series_info
        series = (Series(name=series_name, series_no=series_index),)

    metadata = BookMetadata(
        title=parser.title,
        authors=list(parser.authors),
        series=series,
        genres=parser.tags,
        lang=parser.language_code or "",
        annotation=parser.description or "",
        docdate=parser.docdate or "",
    )

    # Фиксация значений (characterization / pinned)
    assert metadata.title == "У меня девять жизней (шф (продолжатели))"
    assert len(metadata.authors) == 1
    # ADR-019: без запятой → raw-only; full_name из raw
    assert metadata.authors[0].full_name == "Александр Мирер"
    assert metadata.authors[0].raw == "Александр Мирер"
    assert metadata.authors[0] == Author(raw="Александр Мирер")
    assert metadata.genres == ["sf"]
    # Серия: найдена через calibre:series (без index) — номер 0
    assert metadata.series == (Series(name="ШФ (продолжатели)", series_no=0),)
    assert metadata.lang == "ru"
    assert metadata.docdate == "2015"
    assert len(metadata.annotation) == 28  # длина аннотации


def test_series_info_pinned(epub_file):
    """Проверка извлечения серии: EpubParser на mirer.epub.

    mirer.epub имеет calibre:series='ШФ (продолжатели)' но НЕ имеет
    calibre:series_index. EpubParser.series_info извлекает серию
    с номером 0 (решение пользователя по расхождениям шага 1.3:
    серия без index извлекается с номером 0, как legacy).
    """
    parser = EpubParser(epub_file)
    parser.parse()
    series_info = parser.series_info

    # EpubParser: серия извлекается с номером 0 (calibre:series_index отсутствует)
    assert series_info == ("ШФ (продолжатели)", 0), (
        f"EpubParser.series_info должен быть ('ШФ (продолжатели)', 0) "
        f"(серия без index извлекается с номером 0), получено {series_info!r}"
    )
