# -*- coding: utf-8 -*-

from typing import Any

from book_tools.format.util import strip_symbols
from opds_catalog.services.dto import AuthorMetadata, BookMetadata, SeriesMetadata


def to_book_metadata_raw(book_data: Any, filename: str) -> BookMetadata:
    """
    Преобразует данные из create_bookfile (BookMetadata DTO) в унифицированный BookMetadata.
    """
    # Title
    title = book_data.title.strip(strip_symbols) if book_data.title else filename

    # Annotation (DTO: annotation вместо description)
    annotation = book_data.annotation or ""
    annotation = annotation.strip(strip_symbols)

    # Language (DTO: lang вместо language_code)
    lang = book_data.lang.strip(strip_symbols) if book_data.lang else ""

    # Date
    docdate = book_data.docdate or ""

    # Авторы: DTO содержит Sequence[Author] с full_name
    # Оставляем чистое сырое имя; перестановку фамилии и регистр
    # применяет единая BookWriter._normalize_string (не здесь — дедупликация только).
    normalized_authors = []
    seen_authors = set()
    for author in book_data.authors:
        # DTO: Author.full_name вместо dict["name"]
        author_name = author.full_name.strip(strip_symbols) if author.full_name else ""
        if not author_name:
            continue

        if author_name not in seen_authors:
            normalized_authors.append(AuthorMetadata(full_name=author_name))
            seen_authors.add(author_name)

    # Genres normalization (DTO: genres вместо tags)
    normalized_genres = [
        g.lower().strip(strip_symbols) for g in dict.fromkeys(book_data.genres) if g
    ]

    # Series normalization (DTO: Sequence[Series] вместо dict)
    series_meta = []
    for s in book_data.series:
        series_title = s.name.strip() if s.name else ""
        if series_title:
            series_meta.append(SeriesMetadata(name=series_title, series_no=s.series_no))

    return BookMetadata(
        title=title,
        annotation=annotation,
        authors=normalized_authors,
        genres=normalized_genres,
        series=series_meta,
        docdate=docdate,
        lang=lang,
    )
