"""
Data Transfer Objects для метаданных электронных книг.

Единый DTO слоя форматов (REQ-UM-01): Django-free, неизменяемый контракт.
Файловые поля (путь/имя/расширение/размер) в DTO не входят — FileSpec
(book-writer-service REQ-BW-01). Обложка — отдельный механизм
(extract_cover_memory), не DTO (D-UM-5).
"""

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Author:
    """Автор книги. Структурированные данные + полная строка.

    sortkey ОТСУТСТВУЕТ — канон только в BookWriter (ADR-016, ADR-017, REQ-UM-01).
    """

    full_name: str  # всегда заполнен (из структуры или как в источнике)
    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    initials: str = ""


@dataclass(frozen=True)
class Series:
    """Информация о серии книги."""

    name: str = ""
    series_no: int = 0


@dataclass(frozen=True)
class BookMetadata:
    """Метаданные книги — единый DTO слоя форматов (Django-free).

    Файловые поля НЕ входят в DTO (REQ-UM-01): путь/имя/расширение/размер —
    в FileSpec (book-writer-service REQ-BW-01). Обложка — отдельный механизм
    (extract_cover_memory), не DTO (D-UM-5).
    """

    title: str = ""
    authors: Sequence[Author] = ()
    genres: Sequence[str] = ()
    series: Sequence[Series] = ()
    annotation: str = ""
    docdate: str = ""
    lang: str = ""
