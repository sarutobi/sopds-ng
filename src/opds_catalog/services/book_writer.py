"""Сервис сохранения книг с поддержкой кэширования и ленивой загрузки справочников.

Этот сервис инкапсулирует всю логику записи книг в базу данных, обеспечивая
единую точку входа для различных источников данных (INPX, raw_scan).
"""

import logging
import re
from dataclasses import dataclass
from typing import Iterable, Protocol

from book_tools.dto import Author, BookMetadata
from opds_catalog.models import (
    SIZE_AUTHOR_NAME,
    SIZE_BOOK_TITLE,
    SIZE_GENRE,
    SIZE_SERIES,
    Book,
    Catalog,
    bseries,
)
from opds_catalog.models import (
    Author as AuthorModel,
)
from opds_catalog.models import (
    Genre as GenreModel,
)
from opds_catalog.models import (
    Series as SeriesModel,
)
from opds_catalog.utils import getlangcode

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileSpec:
    """Параметры файла-носителя книги, предоставляемые источником."""

    path: str
    filename: str
    rel_path: str
    extension: str
    file_size: int


@dataclass(frozen=True)
class WriteOutcome:
    """Результат сохранения книги; статистика выводится вызывающим кодом."""

    book: Book
    created: bool
    authors_linked: int
    genres_linked: int
    series_linked: int


@dataclass(frozen=True)
class PreparedBook:
    """Подготовленная книга: резолв справочников выполнен (фаза 1).

    Хранит resolved сущности авторов, жанров и серий для последующей записи.
    """

    authors: list[AuthorModel]
    genres: list[GenreModel]
    series: list[SeriesModel]


class SnapshotSource(Protocol):
    """Источник прогревочных строк справочников.

    Позволяет передать результат read-snapshot, выполненного ВНЕ write-транзакции.
    """

    def authors(self) -> Iterable[tuple[str, AuthorModel]]: ...
    def genres(self) -> Iterable[tuple[str, GenreModel]]: ...
    def series(self) -> Iterable[tuple[str, SeriesModel]]: ...


class BookWriter:
    """Сервис сохранения книги со связями. Держит состояние сессии скана."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)
        self._authors: dict[str, AuthorModel] = {}
        self._genres: dict[str, GenreModel] = {}
        self._series: dict[str, SeriesModel] = {}
        self._cats: dict[str, Catalog] = {}

    def _normalize_string(self, value: str, type: str) -> str:
        """Единый канон нормализации строк для ключей кэша и БД (SEC-06).

        Для ``author`` и ``series`` возвращает ключ в UPPER:
        - author: ``"ФАМИЛИЯ ИМЯ"`` (фамилия первой, пробел, без запятой);
        - series: UPPER, спецсимволы → пробел, без повторов пробелов.
        Регистр/перестановка применяется единой этой функцией.
        """
        if not value:
            return ""

        normalized = value.strip()

        if type == "author":
            # Решение D-2: фамилия в начало. Вход "Имя Фам" (без запятой) или
            # "Фам, Имя" (с запятой) — в обоих случаях результат "Фам Имя".
            if "," in normalized:
                # Сплит по ВСЕМ запятым (ADR-019) — запятая не попадает в ключ
                parts = [p.strip() for p in normalized.split(",")]
                normalized = " ".join(p for p in parts if p)
            else:
                words = normalized.split()
                if len(words) > 1:
                    normalized = f"{words[-1]} {' '.join(words[:-1])}"
            normalized = normalized.upper()
        elif type == "genre":
            # Жанры: нижний регистр + strip
            normalized = normalized.lower()
        elif type == "series":
            # Серии: замена спецсимволов на пробел + схлопывание + UPPER.
            # Класс букв включает оба регистра (A-Za-zА-Яа-яЁё): при .upper()
            # ключ становится заглавным, и regex не должен вырезать эти буквы.
            normalized = re.sub(r"[^A-Za-zА-Яа-яЁё0-9]+", " ", normalized)
            normalized = re.sub(r"\s+", " ", normalized).strip().upper()

        return normalized

    def _cache_key(self, value: str, type: str) -> str:
        """Формирует канонический ключ кэша (design §2.6)."""
        normalized = self._normalize_string(value, type)

        size = {
            "author": SIZE_AUTHOR_NAME,
            "genre": SIZE_GENRE,
            "series": SIZE_SERIES,
        }.get(type, 255)

        return normalized[:size]

    def warmup(self, source: SnapshotSource | None = None) -> None:
        """Прогрев кэша справочников из источника (design §4)."""
        if source is None:
            return

        # Заполнение кэша авторов
        for key, author in source.authors():
            self._authors[self._cache_key(key, "author")] = author

        # Заполнение кэша жанров
        for key, genre in source.genres():
            self._genres[self._cache_key(key, "genre")] = genre

        # Заполнение кэша серий
        for key, series in source.series():
            self._series[self._cache_key(key, "series")] = series

    def prepare(self, meta: BookMetadata) -> PreparedBook:
        """Фаза 1: резолв справочников (авторов, жанров, серий) без записи книги.

        Возвращает PreparedBook с resolved сущностями для последующей записи.
        Используется в двухфазной схеме записи: фаза 1 — prepare (autocommit),
        фаза 2 — write (в одной atomic + savepoint по книге).

        Важно: НЕ записывает книгу, только резолвит справочники.
        """
        authors: list[AuthorModel] = []
        for a_meta in meta.authors:
            author = self._resolve_author(a_meta)
            if author is not None:
                authors.append(author)

        genres: list[GenreModel] = []
        for g_name in meta.genres:
            genre = self._resolve_genre(g_name)
            genres.append(genre)

        series: list[SeriesModel] = []
        for s_meta in meta.series:
            series_obj = self._resolve_series(s_meta.name)
            series.append(series_obj)

        return PreparedBook(authors=authors, genres=genres, series=series)

    def write(
        self,
        prepared: PreparedBook,
        *,
        meta: BookMetadata,
        file: FileSpec,
        catalog: Catalog,
        cat_type: int,
    ) -> WriteOutcome:
        """Фаза 2: запись книги и установление связей (с prepared справочниками).

        Создаёт/обновляет книгу и связывает её с подготовленными сущностями
        (авторами, жанрами, сериями).

        Возвращает WriteOutcome со статистикой записи.
        """
        from opds_catalog.utils import p

        # SEC-03: Нормализация данных и защита от DoS/ошибок БД
        title = (meta.title or "").strip() or file.filename

        norm_title = p(title, SIZE_BOOK_TITLE)
        norm_annotation = p(meta.annotation or "", 10000)
        norm_docdate = p(meta.docdate or "", 32)
        norm_lang = p(meta.lang or "", 16)
        norm_format = p(file.extension or "", 8)

        # Идемпотентность по (path, filename)
        try:
            book = Book.objects.get(path=file.rel_path, filename=file.filename)
            book.avail = 2
            book.title = norm_title
            book.annotation = norm_annotation
            book.docdate = norm_docdate
            book.lang = norm_lang
            book.format = norm_format
            book.save()
            # Связи не пересоздаются при нахождении книги
            # (историческое поведение save_book: baseline-снапшоты
            # characterization-тестов фиксируют именно его).
            return WriteOutcome(
                book=book,
                created=False,
                authors_linked=0,
                genres_linked=0,
                series_linked=0,
            )
        except Book.DoesNotExist:
            # Создание новой книги с нормализованными данными
            book = Book.objects.create(
                path=file.rel_path,
                filename=file.filename,
                title=norm_title,
                search_title=norm_title.upper(),
                avail=2,
                catalog=catalog,
                cat_type=cat_type,
                filesize=file.file_size,
                format=norm_format,
                docdate=norm_docdate,
                lang=norm_lang,
                lang_code=getlangcode(norm_title),
                annotation=norm_annotation,
            )

            # Связи с авторами (prepared; резолв выполнен в фазе 1)
            authors_linked = 0
            for author in prepared.authors:
                book.authors.add(author)
                authors_linked += 1

            # Связи с жанрами (prepared)
            genres_linked = 0
            for genre in prepared.genres:
                book.genres.add(genre)
                genres_linked += 1

            # Связи с сериями (prepared + meta.series для ser_no;
            # ser_no — атрибут связи книги, хранится в бд-связи)
            series_linked = 0
            for i, series_obj in enumerate(prepared.series):
                # ser_no берём из meta.series (порядок совпадает с prepared.series)
                if i < len(meta.series):
                    ser_no = meta.series[i].series_no
                else:
                    ser_no = None

                bseries.objects.get_or_create(
                    book=book, ser=series_obj, defaults={"ser_no": ser_no}
                )
                series_linked += 1

            return WriteOutcome(
                book=book,
                created=True,
                authors_linked=authors_linked,
                genres_linked=genres_linked,
                series_linked=series_linked,
            )

    def save_book(
        self,
        meta: BookMetadata,
        *,
        file: FileSpec,
        catalog: Catalog,
        cat_type: int,
    ) -> WriteOutcome:
        """Сохранение книги и установление связей (design §2.1).

        Обёртка prepare + write для совместимости со старым API.
        """
        prepared = self.prepare(meta)
        return self.write(
            prepared,
            meta=meta,
            file=file,
            catalog=catalog,
            cat_type=cat_type,
        )

    def _resolve_author(
        self,
        author_meta: Author | str,
    ) -> AuthorModel | None:
        """Резолвер автора: канон REQ-BW-08 -> кэш -> БД -> create.

        Принимает структурированный ``Author`` (единый DTO), строку ``full_name``
        или legacy-``AuthorMetadata`` (до шага 3, REQ-UM-06).

        Канон (REQ-BW-08):
        1. last_name непустой → ключ = «Фамилия Имя Отчество».upper()
        2. last_name пуст, initials непустой → ключ = initials.upper() (БЕЗ перестановки)
        3. иначе (структурированных полей нет) → fallback: текущая эвристика по full_name
        """
        if isinstance(author_meta, str):
            full_name = author_meta
            last_name = ""
            first_name = ""
            middle_name = ""
            initials = ""
        elif hasattr(author_meta, "last_name"):
            # Единый DTO book_tools.dto.Author (структурные поля)
            full_name = author_meta.full_name
            last_name = author_meta.last_name
            first_name = author_meta.first_name
            middle_name = author_meta.middle_name
            initials = author_meta.initials
        else:
            # Legacy-совместимость: объект только с full_name (без структурных полей)
            full_name = author_meta.full_name
            last_name = ""
            first_name = ""
            middle_name = ""
            initials = ""

        # Канон REQ-BW-08: ключ из структурных данных
        if last_name:
            # last_name → «Фамилия Имя Отчество».upper()
            parts = [last_name, first_name, middle_name]
            full_name_key = " ".join(p for p in parts if p).upper()
        elif initials:
            # initials — без перестановки, UPPER
            full_name_key = initials.upper()
        else:
            # Fallback: эвристика по full_name (текущая логика)
            full_name_key = self._normalize_string(full_name, "author")

        if not full_name_key:
            # Пустой ключ — пропускаем (автор не может быть создан без имени)
            return None

        key = full_name_key[:SIZE_AUTHOR_NAME]
        if key in self._authors:
            return self._authors[key]

        # Поиск по нормализованному ключу (UPPER) в search_full_name
        # filter().first() вместо get(): в search_full_name нет unique,
        # при дублях get() упадёт на MultipleObjectsReturned.
        # order_by('id') — детерминированный выбор при дублях (SEC-аудит)
        author = AuthorModel.objects.filter(search_full_name=key).order_by("id").first()
        if author is None:
            # Отображаемое имя: если full_name пуст, но есть структурные поля — собрать их
            display_name = full_name
            if not display_name:
                # Собрать «имя отчество фамилия» из полей
                parts = [first_name, middle_name, last_name]
                display_name = " ".join(p for p in parts if p)
            if not display_name:
                # Нет ни full_name, ни структурных полей — пропускаем
                return None

            author = AuthorModel.objects.create(
                full_name=display_name[:SIZE_AUTHOR_NAME],
                search_full_name=key,
                lang_code=getlangcode(display_name),
            )

        self._authors[key] = author
        return author

    def _resolve_genre(self, genre_name: str) -> GenreModel:
        """Резолвер жанра: кэш -> БД -> create."""
        key = self._cache_key(genre_name, "genre")
        if key in self._genres:
            return self._genres[key]

        try:
            genre = GenreModel.objects.get(genre=key)
        except GenreModel.DoesNotExist:
            genre = GenreModel.objects.create(
                genre=key,
                section="Unknown genre",
                subsection=key,
            )

        self._genres[key] = genre
        return genre

    def _resolve_series(self, series_name: str) -> SeriesModel:
        """Резолвер серии: кэш -> БД -> create."""
        # Ключ для кэша и поиска в БД всегда нормализован
        key = self._cache_key(series_name, "series")
        if key in self._series:
            return self._series[key]

        try:
            # Поиск по нормализованному ключу в search_ser
            series = SeriesModel.objects.get(search_ser=key)
        except SeriesModel.DoesNotExist:
            # При создании сохраняем оригинальное имя в ser, а ключ в search_ser
            series = SeriesModel.objects.create(
                ser=series_name[:SIZE_SERIES],
                search_ser=key,
                lang_code=getlangcode(series_name),
            )

        self._series[key] = series
        return series

    def exists(self, file: FileSpec) -> bool:
        """Быстрая проверка существования книги по параметрам файла.
        Если книга найдена, обновляет её доступность (avail=2) (SEC-04).
        """
        updated = Book.objects.filter(
            path=file.rel_path, filename=file.filename
        ).update(avail=2)
        return updated > 0
