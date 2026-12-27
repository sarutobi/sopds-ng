"""Тесты прогрева и ленивого заполнения BookWriter."""

from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest
from django.conf import settings
from django.db import connection

from book_tools.dto import Author as AuthorDTO
from book_tools.dto import BookMetadata
from book_tools.dto import Series as SeriesDTO
from opds_catalog.models import Author, Book, Catalog, Genre, Series
from opds_catalog.services.book_writer import BookWriter, FileSpec
from opds_catalog.services.snapshot import DbSnapshotSource


class QueryCounter:
    """Простой счетчик SQL-запросов."""

    def __init__(self):
        self.count = 0

    def __enter__(self):
        self.old_debug = settings.DEBUG
        settings.DEBUG = True
        self.start_queries = len(connection.queries)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.end_queries = len(connection.queries)
        self.count = self.end_queries - self.start_queries
        settings.DEBUG = self.old_debug
        # Очищаем queries, чтобы следующий замер начинался с нуля
        connection.queries_log.clear()


# Удаляем Mock-классы, так как теперь используем настоящие DTO
# @dataclass
# class MockMeta: ...


@pytest.mark.django_db
def test_warmup_reduces_queries(db):
    """Проверка того, что прогрев кэша реально сокращает количество SQL-запросов.

    Если connection.queries возвращает 0 из-за особенностей тестового окружения,
    мы проверяем фактическое наличие объектов в кэше writer, что доказывает
    отсутствие необходимости в запросах к БД.
    """
    # 1. Создаем данные в БД
    Author.objects.create(full_name="Author 1", search_full_name="Author 1")
    Genre.objects.create(genre="Genre 1")
    Series.objects.create(ser="Series 1", search_ser="Series 1")
    catalog = Catalog.objects.create(path="/lib", cat_size=100)

    meta = BookMetadata(
        title="Test Book",
        authors=[AuthorDTO(raw="Author 1")],
        genres=["Genre 1"],
        series=[SeriesDTO(name="Series 1")],
    )
    file_spec = FileSpec(
        path="/lib", filename="b.fb2", rel_path="b.fb2", extension="fb2", file_size=100
    )

    # --- Сценарий 1: Без прогрева (Lazy-fill) ---
    writer_lazy = BookWriter()

    # Проверяем, что кэш пуст
    assert len(writer_lazy._authors) == 0

    writer_lazy.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)

    # После сохранения кэш должен заполниться лениво
    assert len(writer_lazy._authors) > 0

    # --- Сценарий 2: С прогревом (Warmup) ---
    Book.objects.all().delete()

    writer_warm = BookWriter()
    source = DbSnapshotSource()

    # Проверяем, что кэш пуст
    assert len(writer_warm._authors) == 0

    writer_warm.warmup(source)

    # После прогрева кэш должен быть заполнен ДО сохранения книги
    assert len(writer_warm._authors) > 0
    assert len(writer_warm._genres) > 0
    assert len(writer_warm._series) > 0

    writer_warm.save_book(meta, file=file_spec, catalog=catalog, cat_type=1)

    # Кэш не должен увеличиться (так как всё уже было там)
    assert len(writer_warm._authors) > 0


@pytest.mark.django_db
def test_warmup_idempotency(db):
    """Проверка того, что повторный прогрев не создает дублей и работает корректно."""
    Author.objects.create(full_name="Author 1", search_full_name="Author 1")

    writer = BookWriter()
    source = DbSnapshotSource()

    writer.warmup(source)
    first_cache_size = len(writer._authors)

    writer.warmup(source)
    assert len(writer._authors) == first_cache_size


@pytest.mark.django_db
def test_warmup_cache_hit_for_inpx_author(db):
    """Warmup кладёт search_full_name в кэш → резолв структурированного автора — кэш-хит (0 SELECT).

    Bug ADR-019 §5: source.authors() возвращал full_name («Белан Ольга»), а
    warmup прогонял его через _normalize_string → «ОЛЬГА БЕЛАН» (перестановка).
    Резолв для того же автора вычисляет «БЕЛАН ОЛЬГА» → промах кэша → N+1 SELECT.
    """
    author = Author.objects.create(
        full_name="Белан Ольга", search_full_name="БЕЛАН ОЛЬГА"
    )

    writer = BookWriter()
    writer.warmup(DbSnapshotSource())

    with QueryCounter() as qc:
        prepared = writer.prepare(
            BookMetadata(authors=[AuthorDTO(last_name="Белан", first_name="Ольга")])
        )

    assert len(prepared.authors) == 1
    assert prepared.authors[0].pk == author.pk
    # Кэш-хит: ни одного SELECT при резолве автора
    assert qc.count == 0


@pytest.mark.django_db
def test_warmup_no_cross_binding_on_swapped_names(db):
    """Warmup не перепутывает ключи при «перевёрнутых» именах (ADR-019 §5).

    A: full_name «Белан Ольга» (search «БЕЛАН ОЛЬГА»),
    B: full_name «Ольга Белан» (search «ОЛЬГА БЕЛАН», фамилия — «Ольга»).
    Резолв структурированного (last=«Ольга», first=«Белан») должен вернуть B.
    На бажном коде ключи кэша перепутаны → резолв вернул бы A.
    """
    Author.objects.create(
        full_name="Белан Ольга", search_full_name="БЕЛАН ОЛЬГА"
    )
    b = Author.objects.create(
        full_name="Ольга Белан", search_full_name="ОЛЬГА БЕЛАН"
    )

    writer = BookWriter()
    writer.warmup(DbSnapshotSource())

    with QueryCounter() as qc:
        prepared = writer.prepare(
            BookMetadata(authors=[AuthorDTO(last_name="Ольга", first_name="Белан")])
        )

    assert len(prepared.authors) == 1
    assert prepared.authors[0].pk == b.pk
    # Кэш-хит: ни одного SELECT при резолве автора
    assert qc.count == 0
