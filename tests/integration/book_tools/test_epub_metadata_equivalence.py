"""Characterization тест метаданных: EPub (legacy) vs EpubParser на mirer.epub.

DEBT-BT-25, шаг 1.3 (ADR-018): проверка эквивалентности legacy-пути и EpubParser.

Сравнивает метаданные legacy-пути (EPub/EPubOld через services.py) и EpubParser:
- авторы (структурированный Author: dc:creator, роль aut, «Фамилия, Имя» REQ-UM-03)
- серии
- жанры
- аннотация
- docdate
- lang

Legacy BookFile.__add_author__ вызывает normalize_string (схлопывает повторные
пробелы: «Александр  Мирер» → «Александр Мирер»). EpubParser.authors нормализует
текст creator через normalize_string ПЕРЕД split_author_name (решение пользователя
по расхождениям шага 1.3) — full_name совпадает с legacy напрямую, без обёрток.
Серия без calibre:series_index извлекается с номером 0 (как legacy).

Тест проверяет прямую эквивалентность: расхождений нет.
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

    Расхождения шага 1.3 закрыты решением пользователя:
    1. Авторы: EpubParser.authors нормализует текст creator через normalize_string
       ПЕРЕД split_author_name (как legacy BookFile.__add_author__) — full_name
       «Александр Мирер» (одинарный пробел) совпадает напрямую, без обёрток.
    2. Серия: серия без calibre:series_index извлекается с номером 0 (как legacy).
    3. Docdate: оба возвращают "2015" (dc:date без event).

    Тест — реальная эквивалентность: расхождений нет.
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

    # Прямая эквивалентность: авторы сравниваются без обёрток normalize
    # (EpubParser.authors нормализует текст creator как legacy __add_author__)
    assert legacy_metadata.title == new_metadata.title, (
        f"Title не совпадает: legacy='{legacy_metadata.title}', new='{new_metadata.title}'"
    )
    assert legacy_metadata.authors == new_metadata.authors, (
        f"Авторы не совпадают: legacy={legacy_metadata.authors}, new={new_metadata.authors}"
    )
    for legacy_author, new_author in zip(legacy_metadata.authors, new_metadata.authors):
        assert legacy_author.full_name == new_author.full_name, (
            f"Автор не совпадает: legacy='{legacy_author.full_name}', new='{new_author.full_name}'"
        )

    assert legacy_metadata.genres == new_metadata.genres, (
        f"Genres не совпадают: legacy={legacy_metadata.genres}, new={new_metadata.genres}"
    )
    # Серия: прямая эквивалентность — серия без index извлекается с номером 0
    assert legacy_metadata.series == new_metadata.series, (
        f"Серии не совпадают: legacy={legacy_metadata.series}, new={new_metadata.series}"
    )

    assert legacy_metadata.annotation == new_metadata.annotation, (
        f"Annotation не совпадает: legacy='{legacy_metadata.annotation}', new='{new_metadata.annotation}'"
    )
    assert legacy_metadata.docdate == new_metadata.docdate, (
        f"Docdate не совпадает: legacy='{legacy_metadata.docdate}', new='{new_metadata.docdate}'"
    )
    assert legacy_metadata.lang == new_metadata.lang, (
        f"Lang не совпадает: legacy='{legacy_metadata.lang}', new='{new_metadata.lang}'"
    )

    # Фиксируем ожидаемые значения (characterization) — обе реализации
    assert legacy_metadata.title == "У меня девять жизней (шф (продолжатели))"
    assert len(legacy_metadata.authors) == 1
    # full_name — после normalize_string (двойной пробел схлопнут)
    assert legacy_metadata.authors[0].full_name == "Александр Мирер"
    assert legacy_metadata.genres == ["sf"]
    # Серия: найдена через calibre:series (без index) — номер 0
    assert legacy_metadata.series == (Series(name="ШФ (продолжатели)", series_no=0),)
    assert legacy_metadata.lang == "ru"
    assert legacy_metadata.docdate == "2015"
    assert len(legacy_metadata.annotation) == 28  # длина аннотации

    # Фиксируем поведение EpubParser — прямая эквивалентность с legacy
    # EpubParser.authors — full_name после normalize_string (двойной пробел схлопнут)
    assert new_metadata.authors[0].full_name == "Александр Мирер"
    # EpubParser.series_info — серия без calibre:series_index извлекается с номером 0
    assert new_metadata.series == (Series(name="ШФ (продолжатели)", series_no=0),)


def test_series_equivalence(epub_file):
    """Проверка извлечения серии: legacy vs EpubParser на mirer.epub.

    mirer.epub имеет calibre:series='ШФ (продолжатели)' но НЕ имеет
    calibre:series_index. Legacy EPubMetadataParser возвращает
    {"title": "ШФ (продолжатели)", "index": None}; EpubParser.series_info
    извлекает серию с номером 0 (решение пользователя по расхождениям шага 1.3:
    серия без index извлекается с номером 0, как legacy).

    Эквивалентность: обе реализации извлекают серию, EpubParser — с номером 0.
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

    # EpubParser: серия извлекается с номером 0 (calibre:series_index отсутствует)
    assert new_series == ("ШФ (продолжатели)", 0), (
        f"EpubParser.series_info должен быть ('ШФ (продолжатели)', 0) "
        f"(серия без index извлекается с номером 0), получено {new_series!r}"
    )
