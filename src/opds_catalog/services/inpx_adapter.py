"""Адаптер для преобразования сырых данных INPX в унифицированные метаданные книги."""

from book_tools.dto import Author, BookMetadata, Series
from opds_catalog.inpx_parser import (
    sAuthor,
    sDate,
    sGenre,
    sLang,
    sSeries,
    sSerNo,
    sTitle,
)


def to_book_metadata(raw_data: dict, rel_path: str) -> BookMetadata:
    """Преобразует словарь данных из Inpx.parse в BookMetadata.

    :param raw_data: Словарь с данными одной записи из INPX.
    :param rel_path: Относительный путь к архиву/каталогу.
    :returns: Объект BookMetadata.
    """
    # Разделитель «:» уже разобран в InpxParser (inpx_itemseparator) —
    # raw_data[sAuthor] это список значений; каждое разбираем по запятым.
    authors_raw = raw_data.get(sAuthor, [])
    authors: list[Author] = []
    for raw_name in authors_raw:
        name = raw_name.strip()
        if not name:
            # Пустое или состоящее из пробелов значение — автор не создаётся
            continue
        if "," in name:
            # Свой сплит по запятым — НЕ менять (это задача 4.2).
            # full_name убираем; полная строка уходит в raw.
            parts = [part.strip() for part in name.split(",")]
            authors.append(
                Author(
                    raw=name,
                    last_name=parts[0],
                    first_name=parts[1] if len(parts) > 1 else "",
                    middle_name=" ".join(parts[2:]) if len(parts) > 2 else "",
                )
            )
        else:
            # Без запятой: порядок слов неизвестен — только raw
            authors.append(Author(raw=name))

    # Жанры
    genres_raw = raw_data.get(sGenre, [])
    genres = [genre.strip() for genre in genres_raw if genre.strip()]

    # Серии
    series_raw = raw_data.get(sSeries, [])
    series = []
    ser_no_str = raw_data.get(sSerNo, "0").strip()
    try:
        ser_no = int(ser_no_str) if ser_no_str else 0
    except ValueError:
        ser_no = 0

    for s_name in series_raw:
        name = s_name.strip()
        if name:
            series.append(Series(name=name, series_no=ser_no))

    return BookMetadata(
        title=raw_data.get(sTitle, "").strip(),
        authors=authors,
        genres=genres,
        series=series,
        docdate=raw_data.get(sDate, "").strip(),
        lang=raw_data.get(sLang, "ru").strip(),
        annotation="",  # В INPX обычно нет аннотации
    )
