"""Сервисные функции для работы с книгами."""

from __future__ import annotations

from typing import Callable, NamedTuple, TypeVar

from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured
from django.core.paginator import Paginator
from django.db.models import (
    Case,
    Count,
    IntegerField,
    Prefetch,
    Q,
    QuerySet,
    Value,
    When,
)
from django.db.models.functions import Substr
from django.utils.html import strip_tags
from django.utils.translation import gettext as _

from opds_catalog.config import catalog_config
from opds_catalog.models import Author, Book, bookshelf, bseries
from opds_catalog.services import SearchType
from opds_catalog.services.pagination_utils import paginator_to_dict
from opds_catalog.utils import get_lang_name, to_int

T = TypeVar("T")


class SearchResult(NamedTuple):
    """Результат поиска книг с метаданными."""

    queryset: QuerySet[Book]
    breadcrumbs: list[str]
    search_object: str
    is_bookshelf: bool = False


class EntitySearchResult(NamedTuple):
    """Результат поиска сущностей (авторы, серии) с метаданными."""

    queryset: QuerySet
    breadcrumbs: list[str]
    search_object: str
    current_view: str


SearchFunction = Callable[[bool, str, str | None, User | None], QuerySet[Book]]

# Сортировка по умолчанию: язык, название, дата, id (стабильный порядок)
DEFAULT_ORDER_BY = ["lang", "search_title", "-docdate", "id"]


# Стратегии поиска
def find_by_bookshelf(
    auth_enabled: bool, _: str, __: str | None = None, user: User | None = None
) -> QuerySet[Book]:
    """Книги на книжной полки пользователя."""
    if not auth_enabled:
        raise ImproperlyConfigured(
            f"Attempt to read {user} bookshelf from catalog without authorization"
        )
    if user is None:
        return Book.objects.none()
    return Book.objects.filter(bookshelf__user=user).order_by("-bookshelf__readtime")


# Сортировка для серийных поисков: номер в серии (книги без номера в конце), затем дата
SERIES_ORDER_BY = ["bseries__ser_no", "-docdate"]


def find_by_author_and_series(
    _: bool, author_id: str, series_id: str | None = None, __=None
) -> QuerySet[Book]:
    """Поиск книг по автору и серии."""
    return Book.objects.filter(
        authors=to_int(author_id), series=to_int(series_id)
    ).order_by(*SERIES_ORDER_BY)


def find_book_doubles(
    _: bool, book_id: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск дубликатов книги.

    Делегирует в DuplicatesService для обеспечения единой логики
    определения дублей. Исходная книга возвращается первой в выдаче.

    :param _: Флаг авторизации (не используется).
    :param book_id: Идентификатор исходной книги.
    :param __: Второй термин поиска (не используется).
    :param ___: Пользователь (не используется).
    :returns: QuerySet книг-дублей (включая исходную книгу первой).
    """
    from opds_catalog.services.duplicates_service import DuplicatesService

    book_id_int = to_int(book_id)
    qs = DuplicatesService.find_doubles_for_book(book_id_int)
    # Аннотация для сортировки: исходная книга первой (0), остальные потом (1)
    return qs.annotate(
        _is_source=Case(
            When(id=book_id_int, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("_is_source", "id")


def find_books_by_substring(
    _: bool, term: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг по подстроке."""
    return Book.objects.filter(search_title__contains=term.upper()).order_by(
        *DEFAULT_ORDER_BY
    )


def find_books_by_start_letters(
    _: bool, term: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг, начинающихся с заданной последовательности символов."""
    return Book.objects.filter(search_title__startswith=term.upper()).order_by(
        *DEFAULT_ORDER_BY
    )


def find_books_by_exact_match(
    _: bool, term: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг по названию."""
    return Book.objects.filter(search_title=term.upper()).order_by(*DEFAULT_ORDER_BY)


def find_books_by_author(
    _: bool, author_id: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг по автору."""
    return Book.objects.filter(authors=to_int(author_id)).order_by(*DEFAULT_ORDER_BY)


def find_books_by_series(
    _: bool, series_id: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг по серии."""
    return Book.objects.filter(series=to_int(series_id)).order_by(*SERIES_ORDER_BY)


def find_books_by_genre(
    _: bool, genre_id: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книг по жанру."""
    return Book.objects.filter(genres=to_int(genre_id)).order_by(*DEFAULT_ORDER_BY)


def find_book_by_id(
    _: bool, book_id: str, __: str | None = None, ___=None
) -> QuerySet[Book]:
    """Поиск книги по идентификатору."""
    return Book.objects.filter(id=book_id).order_by("id")


SEARCH_BOOK_REGISTRY: dict[str, SearchFunction] = {
    SearchType.BY_USER: find_by_bookshelf,
    SearchType.BY_AUTHOR_AND_SERIES: find_by_author_and_series,
    SearchType.DOUBLES: find_book_doubles,
    SearchType.BY_SUBSTRING: find_books_by_substring,
    SearchType.BY_START_WITH: find_books_by_start_letters,
    SearchType.BY_EXACT_MATCH: find_books_by_exact_match,
    SearchType.BY_AUTHOR: find_books_by_author,
    SearchType.BY_SERIES: find_books_by_series,
    SearchType.BY_GENRE: find_books_by_genre,
    SearchType.BY_ID: find_book_by_id,
}


def search_book(
    search_type: str, term: str, second_term: str | None = None, user=None
) -> QuerySet[Book]:
    """Формирование запроса на выборку книг (legacy API)."""
    search_function = SEARCH_BOOK_REGISTRY.get(search_type)
    if search_function is None:
        raise ValueError(f"Search type '{search_type}' is not supported")
    return search_function(catalog_config.AUTH_ENABLED, term, second_term, user)


def search_book_with_metadata(
    search_type: str, term: str, second_term: str | None = None, user=None
) -> SearchResult:
    """
    Формирование запроса на выборку книг и связанных с ним метаданных
    (хлебные крошки, объект поиска).
    """
    # 1. Получаем базовый QuerySet через существующий реестр
    books = search_book(search_type, term, second_term, user)

    # 2. Определяем метаданные в зависимости от типа поиска
    breadcrumbs = [_("Books")]
    search_object = "title"
    is_bookshelf = False

    if search_type in ("m", "b"):
        breadcrumbs.extend([_("Search by title"), term])
        search_object = "title"
    elif search_type == "a":
        from opds_catalog.services import authors_services

        aname = authors_services.get_author_name(id=term)
        breadcrumbs.extend([_("Search by author"), aname])
        search_object = "author"
    elif search_type == "s":
        from opds_catalog.services import series_services

        ser = series_services.get_series_name(term)
        breadcrumbs.extend([_("Search by series"), ser])
        search_object = "series"
    elif search_type == "g":
        try:
            from opds_catalog.models import Genre

            genre = Genre.objects.get(id=term)
            breadcrumbs.extend([_("Search by genre"), genre.section, genre.subsection])
        except (Genre.DoesNotExist, ValueError):
            breadcrumbs.append(_("Search by genre"))
        search_object = "genre"
    elif search_type == "u":
        breadcrumbs.extend([_("Bookshelf"), user.username if user else ""])
        search_object = "title"
        is_bookshelf = True
    elif search_type == "d":
        try:
            book_id = to_int(term)
            mbook = Book.objects.only("title").get(id=book_id)
            breadcrumbs.extend([_("Doubles for book"), mbook.title])
        except (Book.DoesNotExist, ValueError):
            breadcrumbs.append(_("Doubles"))
        search_object = "title"
    elif search_type == "as":
        from opds_catalog.services import authors_services, series_services

        # Для типа 'as' term - это author_id, second_term - это series_id
        aname = authors_services.get_author_name(id=term)
        ser = series_services.get_series_name(second_term)
        breadcrumbs.extend([_("Search by author and series"), aname, ser])
        search_object = "author"

    return SearchResult(
        queryset=books,
        breadcrumbs=breadcrumbs,
        search_object=search_object,
        is_bookshelf=is_bookshelf,
    )


def _build_book_item(row: Book, user=None, auth_enabled=False) -> dict:
    """Преобразует Book в словарь для постраничного вывода.

    Требует prefetch_related:
      - Prefetch('authors', to_attr='c_authors')
      - Prefetch('genres', to_attr='c_genres')
      - Prefetch('bseries_set', queryset=bseries.objects.select_related('ser').order_by('ser_no'), to_attr='c_ser_no')
    При auth_enabled дополнительно:
      - Prefetch('bookshelf_set', queryset=bookshelf.objects.filter(user=user), to_attr='c_bookshelf')
    """
    authors_list = [{"id": a.id, "full_name": a.full_name} for a in row.c_authors]
    genres_list = [{"id": g.id, "subsection": g.subsection} for g in row.c_genres]

    # Объединяем серию и её номер в один список объектов
    series_list = [
        {"id": s.ser_id, "ser": s.ser.ser, "no": s.ser_no} for s in row.c_ser_no
    ]

    readtime = None
    if auth_enabled and hasattr(row, "c_bookshelf") and row.c_bookshelf:
        readtime = row.c_bookshelf[0].readtime

    return {
        "doubles": 0,
        "lang_code": row.lang_code,
        "lang": get_lang_name(row.lang),
        "filename": row.filename,
        "path": row.path,
        "registerdate": row.registerdate,
        "id": row.id,
        "annotation": strip_tags(row.annotation),
        "docdate": row.docdate,
        "format": row.format,
        "title": row.title,
        "filesize": row.filesize,
        "authors": authors_list,
        "genres": genres_list,
        "series": series_list,
        "readtime": readtime,
    }


def _dedup_items(
    items: list[dict],
) -> tuple[list[dict], str, set]:
    """Схлопывает последовательные элементы с одинаковым названием+автором."""
    if not items:
        return [], "", set()

    deduped: list[dict] = []
    prev_title = ""
    prev_authors_set: set[int] = set()

    for p in items:
        title: str = p["title"]
        authors_set: set[int] = {a["id"] for a in p["authors"]}
        if title.upper() == prev_title.upper() and authors_set == prev_authors_set:
            deduped[-1]["doubles"] += 1
        else:
            deduped.append(p)
        prev_title = title
        prev_authors_set = authors_set

    return deduped, prev_title, prev_authors_set


def paginated_book_content(
    books: QuerySet[Book, Book],
    page_num: int,
    search_doubles: bool = False,
    user=None,
    auth_enabled: bool = False,
) -> tuple[list[dict], dict]:
    """Постраничный вывод списка книг.

    :param books: QuerySet книг с применённым search_filter.
    :param page_num: Номер страницы.
    :param search_doubles: Если True — не скрывать дубликаты.
    :param user: Пользователь (нужен для readtime, auth должен быть включен).
    :param auth_enabled: Флаг авторизации.

    :returns: (items, paginator_dict)
    """
    maxitems = catalog_config.MAX_ITEMS

    # Prefetch связанных объектов для устранения N+1
    prefetch = [
        Prefetch("authors", to_attr="c_authors"),
        Prefetch("genres", to_attr="c_genres"),
        Prefetch(
            "bseries_set",
            queryset=bseries.objects.select_related("ser").order_by("ser_no"),
            to_attr="c_ser_no",
        ),
    ]
    if auth_enabled and user is not None:
        prefetch.append(
            Prefetch(
                "bookshelf_set",
                queryset=bookshelf.objects.filter(user=user),
                to_attr="c_bookshelf",
            )
        )
    # Применяем сортировку по умолчанию только если поиск её ещё не задал
    # (серийные поиски сортируются по номеру в серии, книжная полка — по времени чтения)
    if not books.query.order_by:
        books = books.order_by(*DEFAULT_ORDER_BY)
    books = books.prefetch_related(*prefetch)

    django_paginator = Paginator(books, maxitems)
    page = django_paginator.page(page_num)

    summary_DOUBLES_HIDE = catalog_config.DOUBLES_HIDE and not search_doubles

    # Собираем элементы страницы
    if summary_DOUBLES_HIDE and page.has_previous():
        # Добавляем последний элемент предыдущей страницы для корректной
        # дедупликации на границе страниц
        prev_page = django_paginator.page(page.previous_page_number())
        page_objects = [prev_page.object_list[len(prev_page.object_list) - 1]] + list(
            page.object_list
        )
    else:
        page_objects = list(page.object_list)

    items = [
        _build_book_item(row, user=user, auth_enabled=auth_enabled)
        for row in page_objects
    ]

    if summary_DOUBLES_HIDE:
        items, prev_title, prev_authors_set = _dedup_items(items)

        # Удаляем граничный элемент с предыдущей страницы
        if page.has_previous() and items:
            items.pop(0)

        # "Вытягиваем" дубликаты со следующей страницы
        if page.has_next() and items:
            next_page = django_paginator.page(page.next_page_number())
            for row in next_page.object_list:
                authors_set = {a.id for a in row.c_authors}
                if (
                    row.title.upper() == prev_title.upper()
                    and authors_set == prev_authors_set
                ):
                    items[-1]["doubles"] += 1
                else:
                    break

    return items, paginator_to_dict(page)


def book_description(item) -> str:
    """Форматирование описания книги.

    Принимает нормализованный dict (см. `_build_book_item`).
    """
    s = [
        f"<b> {_('Book name:')}</b> {item['title']}<br/>",
    ]
    if item["authors"]:
        s.append(
            _(
                "<b>Authors: </b>%s<br/>"
                % ", ".join(a["full_name"] for a in item["authors"])
            )
        )
    if item["genres"]:
        s.append(
            _(
                "<b>Genres: </b>%s<br/>"
                % ", ".join(g["subsection"] for g in item["genres"])
            )
        )
    if item["series"]:
        series_info = ", ".join([f"{s['ser']} ({s['no']})" for s in item["series"]])
        s.append(_("<b>Series: </b>%s<br/>") % series_info)
    s.append(
        _(
            f"<b>File: </b>{item['filename']}<br/><b>File size: </b>{item['filesize']}<br/><b>Changes date: </b>{item['docdate']}<br/>"
        )
    )
    s.append(f"<p class='book'>{item['annotation']}</p>")
    return "".join(s)


def find_books_by_template(
    chars: str, length: int, lang_code: int | None = None
) -> QuerySet:
    """Поиск книг по шаблону.

    :param chars: Шаблон начала названия книги.
    :param length: Длина шаблона.
    :param lang_code: Опциональный код языка для фильтрации.
    :returns: Запрос для поиска книг по шаблону.
    """
    books = (
        Book.objects.filter(search_title__startswith=chars)
        .annotate(
            l=Value(length, output_field=IntegerField()),
            sid=Substr("search_title", 1, length),
        )
        .values("l", "sid")
        .annotate(cnt=Count("sid"))
        .order_by("sid")
    )
    if lang_code:
        books = books.filter(lang_code=lang_code)

    return books


def author_books_count(author: Author | int) -> int:
    """Подсчет числа книг для автора."""
    return Book.objects.filter(authors=author).count()


def filter_books(query: str, authors_only: bool = False):
    """
    Универсальный поиск книг по названию и авторам.
    Используется в основном ботом.

    :param query: Строка поиска
    :param authors_only: Если True, искать только по авторам
    :return: QuerySet книг
    """
    if not query:
        return Book.objects.none()

    if authors_only:
        return Book.objects.filter(
            authors__search_full_name__icontains=query
        ).distinct()

    # Поиск по названию ИЛИ по авторам
    return Book.objects.filter(
        Q(title__icontains=query) | Q(authors__search_full_name__icontains=query)
    ).distinct()


def search_entities(
    entity_type: str, search_type: str, term: str
) -> EntitySearchResult:
    """
    Универсальный поиск сущностей (авторы, серии).

    :param entity_type: 'author' или 'series'
    :param search_type: 'm' (contains), 'b' (startswith), 'e' (exact)
    :param term: поисковый запрос
    """
    if entity_type == "author":
        from opds_catalog.models import Author

        if search_type == "m":
            queryset = Author.objects.filter(search_full_name__contains=term.upper())
        elif search_type == "b":
            queryset = Author.objects.filter(search_full_name__startswith=term.upper())
        elif search_type == "e":
            queryset = Author.objects.filter(search_full_name=term.upper())
        else:
            queryset = Author.objects.none()

        search_object = "author"
        breadcrumbs = [_("Authors"), _("Search"), term]
        current_view = "authors"
        queryset = queryset.annotate(book_count=Count("book")).order_by(
            "search_full_name"
        )

    elif entity_type == "series":
        from opds_catalog.models import Series

        if search_type == "m":
            queryset = Series.objects.filter(search_ser__contains=term.upper())
        elif search_type == "b":
            queryset = Series.objects.filter(search_ser__startswith=term.upper())
        elif search_type == "e":
            queryset = Series.objects.filter(search_ser=term.upper())
        else:
            queryset = Series.objects.none()

        search_object = "series"
        breadcrumbs = [_("Series"), _("Search"), term]
        current_view = "series"
        queryset = queryset.annotate(book_count=Count("book")).order_by("search_ser")
    else:
        raise ValueError(f"Unsupported entity type: {entity_type}")

    return EntitySearchResult(
        queryset=queryset,
        breadcrumbs=breadcrumbs,
        search_object=search_object,
        current_view=current_view,
    )
