"""Characterization тест метаданных: EPub (legacy) vs EpubParser на mirer.epub.

DEBT-BT-25, шаг 1.3 (ADR-018): проверка ДО переключения parse_epub на EpubParser.

Сравнивает метаданные legacy-пути (EPub/EPubOld через services.py) и EpubParser:
- авторы (структурированный Author: dc:creator, роль aut, «Фамилия, Имя» REQ-UM-03)
- серии
- жанры
- аннотация
- docdate
- lang

Расхождение: legacy BookFile.__add_author__ вызывает normalize_string (схлопывает
повторные пробелы: «Александр  Мирер» → «Александр Мирер»). EpubParser.authors
нормализацию не делает — full_name как в источнике. На mirer.epub источник —
«Александр  Мирер» (двойной пробел). Legacy-поведение фиксируется как эталон;
после переключения на EpubParser full_name будет как в источнике (без нормализации).

Тест фиксирует текущее поведение legacy-пути (должен быть зелёным на legacy).
"""

import os

import pytest

from book_tools.dto import Author, BookMetadata, Series
from book_tools.format.epub import EPub
from book_tools.format.parsers import EpubParser, split_author_name
from tests.helpers import read_file_as_iobytes


@pytest.fixture(scope="module")
def epub_file(test_rootlib):
    """BytesIO с mirer.epub из test_rootlib."""
    return read_file_as_iobytes(os.path.join(test_rootlib, "mirer.epub"))


def test_metadata_equivalence(epub_file):
    """Legacy (EPub через services.parse_epub) и EpubParser возвращают эквивалентные метаданные.

    Проверяется на mirer.epub — EPUB с автором «Александр  Мирер» (dc:creator без role,
    двойной пробел в источнике), жанром «sf», языком «ru», docdate «2015», серией
    «ШФ (продолжатели)» (calibre:series без calibre:series_index).

    Legacy путь: EPub -> EPubMetadataParser -> split_author_name -> BookMetadata
    Новый путь: EpubParser -> direct properties -> BookMetadata

    Расхождения (задокументированы):
    1. Авторы: legacy BookFile.__add_author__ вызывает normalize_string — full_name
       схлопывает повторные пробелы («Александр  Мирер» → «Александр Мирер»).
       EpubParser.authors не нормализует — full_name как в источнике.
    2. Серия: legacy EPubMetadataParser находит calibre:series без calibre:series_index
       и возвращает {"title": "ШФ (продолжатели)", "index": None}. EpubParser.series_info
       требует наличие calibre:series_index — без него возвращает None.
       На mirer.epub index отсутствует → legacy: серия есть, EpubParser: серии нет.
    3. Docdate: оба возвращают "2015" (dc:date без event).

    Эквивалентность проверяется после нормализации авторов; серия фиксируется
    как расхождение (legacy-эталон для characterization).
    """
    # Legacy: EPub через parse_epub (services.py)
    epub_file.seek(0)
    legacy_epub = EPub(epub_file, "mirer.epub")

    # Извлекаем метаданные из legacy пути (как в parse_epub)
    authors: list[Author] = []
    seen_authors: set[str] = set()
    for a in legacy_epub.authors:
        author = split_author_name(a.get("name", ""))
        if not author.full_name.strip():
            continue
        if author.full_name in seen_authors:
            continue
        seen_authors.add(author.full_name)
        authors.append(author)

    series: tuple[Series, ...] = ()
    if legacy_epub.series_info:
        idx = legacy_epub.series_info.get("index")
        series = (
            Series(
                name=legacy_epub.series_info.get("title", ""),
                series_no=int(idx) if idx else 0,
            ),
        )

    docdate: str = legacy_epub.docdate or ""

    annotation: str | None = None
    if legacy_epub.description:
        annotation = (
            legacy_epub.description
            if isinstance(legacy_epub.description, str)
            else legacy_epub.description.decode("utf-8")
        )

    legacy_metadata = BookMetadata(
        title=legacy_epub.title,
        authors=authors,
        series=series,
        genres=legacy_epub.tags or [],
        lang=legacy_epub.language_code or "",
        annotation=annotation or "",
        docdate=docdate,
    )
    legacy_epub.close()

    # Новый: EpubParser
    epub_file.seek(0)
    parser = EpubParser(epub_file)
    parser.parse()

    new_series: tuple[Series, ...] = ()
    if parser.series_info:
        # EpubParser.series_info возвращает tuple[str, int] | None
        series_name, series_index = parser.series_info
        new_series = (Series(name=series_name, series_no=series_index),)

    new_metadata = BookMetadata(
        title=parser.title,
        authors=list(parser.authors),
        series=new_series,
        genres=parser.tags,
        lang=parser.language_code or "",
        annotation=parser.description or "",
        docdate=parser.docdate or "",
    )

    # Нормализация для сравнения (legacy схлопывает повторные пробелы)
    def normalize_full_name(name: str) -> str:
        return " ".join(name.split())

    # Проверяем эквивалентность всех полей (после нормализации имён авторов)
    assert legacy_metadata.title == new_metadata.title, (
        f"Title не совпадает: legacy='{legacy_metadata.title}', new='{new_metadata.title}'"
    )

    # Авторы: сравнение после нормализации full_name
    assert len(legacy_metadata.authors) == len(new_metadata.authors), (
        f"Количество авторов не совпадает: legacy={len(legacy_metadata.authors)}, new={len(new_metadata.authors)}"
    )
    for legacy_author, new_author in zip(legacy_metadata.authors, new_metadata.authors):
        assert normalize_full_name(legacy_author.full_name) == normalize_full_name(
            new_author.full_name
        ), (
            f"Автор не совпадает: legacy='{legacy_author.full_name}', new='{new_author.full_name}'"
        )

    assert legacy_metadata.genres == new_metadata.genres, (
        f"Genres не совпадают: legacy={legacy_metadata.genres}, new={new_metadata.genres}"
    )
    # Серия: РАСХОЖДЕНИЕ — legacy находит серию без index, EpubParser — нет
    # (calibre:series есть, calibre:series_index нет → EpubParser возвращает None)
    # Эквивалентность серии проверяется отдельно в test_series_equivalence

    assert legacy_metadata.annotation == new_metadata.annotation, (
        f"Annotation не совпадает: legacy='{legacy_metadata.annotation}', new='{new_metadata.annotation}'"
    )
    assert legacy_metadata.docdate == new_metadata.docdate, (
        f"Docdate не совпадает: legacy='{legacy_metadata.docdate}', new='{new_metadata.docdate}'"
    )
    assert legacy_metadata.lang == new_metadata.lang, (
        f"Lang не совпадает: legacy='{legacy_metadata.lang}', new='{new_metadata.lang}'"
    )

    # Фиксируем ожидаемые значения (characterization) — legacy-эталон
    assert legacy_metadata.title == "У меня девять жизней (шф (продолжатели))"
    assert len(legacy_metadata.authors) == 1
    # Legacy full_name — после normalize_string (двойной пробел схлопнут)
    assert legacy_metadata.authors[0].full_name == "Александр Мирер"
    assert legacy_metadata.genres == ["sf"]
    # Legacy серия: найдена через calibre:series (без index)
    assert legacy_metadata.series == (Series(name="ШФ (продолжатели)", series_no=0),)
    assert legacy_metadata.lang == "ru"
    assert legacy_metadata.docdate == "2015"
    assert len(legacy_metadata.annotation) == 28  # длина аннотации

    # Фиксируем поведение EpubParser (после переключения будет эталоном)
    # EpubParser.authors — full_name как в источнике (двойной пробел сохранён)
    assert new_metadata.authors[0].full_name == "Александр  Мирер"
    # EpubParser.series_info — None (нет calibre:series_index)
    assert new_metadata.series == ()


def test_series_equivalence(epub_file):
    """Проверка извлечения серии: legacy vs EpubParser на mirer.epub.

    mirer.epub имеет calibre:series='ШФ (продолжатели)' но НЕ имеет
    calibre:series_index. Legacy EPubMetadataParser возвращает
    {"title": "ШФ (продолжатели)", "index": None}; EpubParser.series_info
    возвращает None (требует index).

    Это расхождение задокументировано: после переключения на EpubParser
    серия «ШФ (продолжатели)» перестанет извлекаться.
    """
    # Legacy
    epub_file.seek(0)
    legacy_epub = EPub(epub_file, "mirer.epub")
    legacy_series = legacy_epub.series_info
    legacy_epub.close()

    # Новый
    epub_file.seek(0)
    parser = EpubParser(epub_file)
    parser.parse()
    new_series = parser.series_info

    # Legacy: серия есть (calibre:series найден, index=None)
    assert legacy_series == {"title": "ШФ (продолжатели)", "index": None}, (
        f"Legacy series_info: ожидалось {{'title': 'ШФ (продолжатели)', 'index': None}}, "
        f"получено {legacy_series!r}"
    )

    # EpubParser: серии нет (calibre:series_index отсутствует → None)
    assert new_series is None, (
        f"EpubParser.series_info должен быть None (нет calibre:series_index), "
        f"получено {new_series!r}"
    )
