"""
Data Transfer Objects для метаданных электронных книг.

Единый DTO слоя форматов (REQ-UM-01): Django-free, неизменяемый контракт.
Файловые поля (путь/имя/расширение/размер) в DTO не входят — FileSpec
(book-writer-service REQ-BW-01). Обложка — отдельный механизм
(extract_cover_memory), не DTO (D-UM-5).
"""

import re
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class Author:
    """Автор книги. Структурированные данные; full_name — динамическая генерация.

    sortkey ОТСУТСТВУЕТ — канон только в BookWriter (ADR-016, ADR-017, REQ-UM-01).

    Правила генерации full_name (ADR-019, D-UM-8):
    - есть структурные поля (last/first/middle, непустые) → «Фамилия Имя Отчество»:
      склейка непустых частей через пробел; КАЖДАЯ часть очищается от запятых;
    - только initials (структуры нет) → full_name = initials;
    - нет структуры и initials → full_name = raw как есть;
    - ничего нет → пустая строка.

    :ivar first_name: Имя автора.
    :ivar middle_name: Отчество автора.
    :ivar last_name: Фамилия автора.
    :ivar initials: Инициалы (когда нет структурных полей).
    :ivar raw: Сырая строка для raw-only случаев (MOBI, имена без запятых).
    """

    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    initials: str = ""
    raw: str = ""

    @property
    def full_name(self) -> str:
        """Динамически генерируемое полное имя автора.

        Формат: «Фамилия Имя Отчество» (ADR-019).

        Правила:
        - есть структурные поля → «Фамилия Имя Отчество» (склейка непустых частей);
        - только initials → initials;
        - нет структуры и initials → raw;
        - ничего нет → пустая строка.

        Каждая часть очищается от запятых, повторные пробелы сворачиваются.

        :return: Полное имя автора в формате «Фамилия Имя Отчество».
        """
        # Структурные поля — склейка непустых частей
        parts = [self.last_name, self.first_name, self.middle_name]
        cleaned = []
        for part in parts:
            if part:
                # Очистка от запятых, сворачивание пробелов, trim
                cleaned_part = re.sub(r"\s+", " ", part.replace(",", " ")).strip()
                if cleaned_part:
                    cleaned.append(cleaned_part)

        if cleaned:
            return " ".join(cleaned)

        # Только initials
        if self.initials:
            return self.initials

        # Raw-only (MOBI, имена без запятых)
        if self.raw:
            return self.raw

        return ""


def parse_author_name(raw: str) -> Author:
    """Разбор строки авторного имени по запятым (ADR-019, REQ-UM-08).

    Логика:
    - split по ВСЕМ запятым (`raw.split(",")`), trim каждой части;
    - частей ≥ 2: last_name=часть[0], first_name=часть[1],
      middle_name=" ".join(часть[2:]) (НЕпустые части через пробел; ПУСТЫЕ части
      сохраняют позицию: «Белан,,Сергеевич» → last=Белан, first="", middle=Сергеевич;
      «Белан,Ольга,» → last=Белан, first=Ольга, middle="");
    - без запятых → raw-only: raw=исходная строка (trim), структурные поля пустые;
    - пустая строка (или только пробелы) → пустой Author (все поля пустые;
      вызывающая сторона сама решает не создавать запись).

    :param raw: Строка авторного имени (может содержать запятые).
    :return: Author со структурой или raw-only.
    """
    if not raw or not raw.strip():
        return Author()

    text = raw.strip()

    if "," not in text:
        # Без запятых — raw-only
        return Author(raw=text)

    # Разбиение по ВСЕМ запятым
    parts = [part.strip() for part in text.split(",")]

    last_name = parts[0]
    first_name = parts[1] if len(parts) > 1 else ""
    middle_parts = parts[2:] if len(parts) > 2 else []
    middle_name = " ".join(part for part in middle_parts if part)

    return Author(
        last_name=last_name,
        first_name=first_name,
        middle_name=middle_name,
    )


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
