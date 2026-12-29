"""Сервис определения дубликатов книг.

Единая точка логики обнаружения дубликатов. В дальнейшем
планируется вынести в плагин (Release 2.0).
"""

from __future__ import annotations

from django.db.models import QuerySet

from opds_catalog.models import Book


class DuplicatesService:
    """Сервис определения дубликатов книг.

    Критерии идентичности двух книг:
    - Одинаковое название (нормализованное).
    - Одинаковый язык.
    - Одинаковый состав авторов (порядок не важен).

    Книги на разных языках — это РАЗНЫЕ книги, даже если
    у них совпадают название и авторы.
    """

    @staticmethod
    def _make_signature(book: Book) -> str:
        """Формирует сигнатуру книги для сравнения.

        Использует ``search_title`` книги (нормализованное название в верхнем регистре)
        и ``search_full_name`` авторов вместо их ID, чтобы сравнение было устойчиво
        при наличии разных записей авторов с одинаковыми именами.

        Единый критерий идентичности для сканнера, веб-интерфейса и фида.

        :param book: Книга для анализа.
        :returns: Строка-сигнатура: ``search_title|lang|sorted_author_names``.
        """
        title = (book.search_title or (book.title or "").upper()).strip()
        lang = book.lang or ""
        author_names = sorted(book.authors.values_list("search_full_name", flat=True))
        return f"{title}|{lang}|{','.join(author_names)}"

    @staticmethod
    def find_doubles_for_book(book_id: int) -> QuerySet[Book]:
        """Возвращает всю группу дублей для указанной книги (включая её саму).

        Группа дублей — все книги с тем же ``search_title``, ``lang`` и составом авторов.
        Исходная книга входит в группу, чтобы веб-интерфейс мог отобразить её первой.

        :param book_id: Идентификатор книги.
        :returns: QuerySet книг-дублей (включая исходную книгу).
        """
        try:
            # Контракт: search_title хранится в верхнем регистре (book_writer.py:236).
            # Фильтр по search_title даёт btree index lookup вместо seq scan.
            book = Book.objects.only("title", "lang", "search_title").get(id=book_id)
        except Book.DoesNotExist:
            return Book.objects.none()

        target_authors = set(book.authors.values_list("search_full_name", flat=True))
        target_lang = book.lang or ""

        candidates = Book.objects.filter(
            lang=target_lang, search_title=book.search_title
        )

        ids = []
        for candidate in candidates:
            cand_authors = set(
                candidate.authors.values_list("search_full_name", flat=True)
            )
            if cand_authors == target_authors:
                ids.append(candidate.id)

        if not ids:
            return Book.objects.none()
        return Book.objects.filter(id__in=ids)

    @staticmethod
    def find_first_double_ids(book_ids: list[int]) -> dict[int, int]:
        """Для каждого id книги возвращает id её первого дубля (если есть).

        Оптимизация: загружает книги из ``book_ids`` плюс их потенциальных
        дублей (по ``search_title`` и ``lang``) одним запросом с ``prefetch_related``.

        Исходная книга исключается из совпадений только по ``id`` (``cand.id != book.id``),
        чтобы группа дублей целиком на одной странице фида получила ссылку на первый дубль.

        :param book_ids: Список идентификаторов книг.
        :returns: ``{book_id: first_double_id}`` — только для книг, у которых
                  есть хотя бы один дубль.
        """
        if not book_ids:
            return {}

        target_books = list(
            Book.objects.filter(id__in=book_ids)
            .only("id", "title", "lang", "search_title")
            .prefetch_related("authors")
        )
        if not target_books:
            return {}

        # Загружаем потенциальных дублей по search_title (contract: upper()) и lang
        # за один запрос. Фильтр по search_title использует btree-индекс.
        from django.db.models import Q

        query = Q()
        for book in target_books:
            query |= Q(search_title=book.search_title, lang=book.lang or "")

        candidates = list(Book.objects.filter(query))

        candidates_by_key: dict[tuple[str, str], list[Book]] = {}
        for cand in candidates:
            key = (cand.search_title, cand.lang or "")
            candidates_by_key.setdefault(key, []).append(cand)

        result: dict[int, int] = {}
        for book in target_books:
            target_authors = set(
                book.authors.values_list("search_full_name", flat=True)
            )
            key = (book.search_title, book.lang or "")
            for cand in candidates_by_key.get(key, []):
                cand_authors = set(
                    cand.authors.values_list("search_full_name", flat=True)
                )
                if cand.id != book.id and cand_authors == target_authors:
                    result[book.id] = cand.id
                    break

        return result

    @staticmethod
    def find_all_duplicates() -> dict[int, QuerySet[Book]]:
        """Находит все группы дублей в системе.

        :returns: Словарь ``{book_id: QuerySet дублей этой книги}``.
                  В результат попадают только книги, у которых есть хотя бы
                  один дубль.
        """
        result: dict[int, QuerySet[Book]] = {}

        # Группируем книги по сигнатуре.
        groups: dict[str, list[Book]] = {}
        for book in Book.objects.all().prefetch_related("authors"):
            sig = DuplicatesService._make_signature(book)
            groups.setdefault(sig, []).append(book)

        # Для каждой группы с более чем одной книгой заполняем результат.
        for sig, books in groups.items():
            if len(books) < 2:
                continue
            for book in books:
                doubles_ids = [b.id for b in books if b.id != book.id]
                if doubles_ids:
                    result[book.id] = Book.objects.filter(id__in=doubles_ids)

        return result
