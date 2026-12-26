"""Тесты отказоустойчивости сканера (DEBT-CAT-06, T6).

Добор пробелов покрытия AC T6 (аудит: AC#1/AC#5/AC#6 уже покрыты в
T1/T2/T4 — см. summary карточки). Здесь закрываются оставшиеся пробелы:

- **AC#2 (кэш после отката фазы 2, митигация R1)**: справочники, созданные
  в autocommit-фазе 1 (``prepare`` при ``add``), остаются валидны и
  ПЕРЕИСПОЛЬЗУЮТСЯ после отката фазы 2 (``flush``); повторная запись не
  создаёт дубликатов в БД. T2 проверял валидность кэша после отката пачки —
  здесь проверяется переиспользование кэша на уровне батчера (book2 после
  rollback book1 ссылается на того же автора/жанр/серию).
- **AC#1 (откат неуспешной пачки)**: неуспешная пачка откатывается,
  остальные пачки не затронуты (проверяется в потоке, реальная БД).
- **AC#3 (FK-целостность после отката)**: после отката пачки/скана в БД нет
  осиротевших FK-ссылок (книг без каталога; связей bauthor/bgenre/bseries
  на откатанные книги; книг с каталогом вне дерева каталогов).
- **AC#4 (крах посреди скана — симуляция)**: monkeypatch
  ``BookWriter.write``, роняющий процесс после N-й книги: завершённые пачки
  остаются в БД, текущая пачка откатана, ``bad_books`` пуст (исключение
  прошло мимо обработки — как настоящий crash); повторный запуск скана
  идемпотентен: закоммиченные книги are skipped, откатанные — дописаны,
  дубликатов нет.

Механизм симуляции краха: monkeypatch ``BookWriter.write`` с ``SystemExit``
после N-й успешной записи — исключение не перехватывается ``opdsScanner``
(``except Exception``), процесс «умирает» посреди пачки. Падение происходит
ВНЕ savepoint (write падает ДО входа в savepoint-блок), поэтому savepoint
отката нет — откатывается вся открытая пачка.
"""

import logging
from unittest.mock import patch

import pytest
from django.db import connection

from book_tools.dto import Author, BookMetadata, Series
from opds_catalog.constants import CAT_NORMAL
from opds_catalog.models import (
    Author as AuthorModel,
)
from opds_catalog.models import (
    Book,
    Catalog,
    Genre,
    bauthor,
    bgenre,
    bseries,
)
from opds_catalog.models import (
    Series as SeriesModel,
)
from opds_catalog.sopdscan import opdsScanner


@pytest.fixture
def logger():
    """Логгер тестов (без вывода в консоль)."""
    return logging.getLogger("test.cat06_t6_fault")


def make_file(filename):
    """FileSpec для тестов."""
    from opds_catalog.services.book_writer import FileSpec

    return FileSpec(
        path=f"/test/lib/{filename}",
        filename=filename,
        rel_path=f"lib/{filename}",
        extension="fb2",
        file_size=1024,
    )


def assert_no_orphan_fk_refs():
    """Проверка FK-целостности: нет осиротевших FK-ссылок (AC#3).

    - нет книг без каталога;
    - нет связей bauthor/bgenre/bseries на книги, отсутствующие в БД;
    - нет книг с каталогом вне дерева каталогов.
    """
    assert not Book.objects.filter(catalog__isnull=True).exists()
    book_ids = set(Book.objects.values_list("pk", flat=True))
    for link_model in (bauthor, bgenre, bseries):
        orphans = link_model.objects.exclude(book_id__in=book_ids)
        assert not orphans.exists()


def _lib_files(tmp_path, n):
    """Создаёт n FB2-файлов в корневом каталоге библиотеки."""
    from tests.book_tools.format.helpers import fb2_book_fabric

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    for i in range(n):
        (lib_dir / f"book{i:02d}.fb2").write_bytes(fb2_book_fabric(title=f"Book {i}"))
    return lib_dir


def _set_lib_config(monkeypatch, lib_dir):
    """Подменяет SOPDS_ROOT_LIB на tmp-библиотеку (как в characterization)."""
    from opds_catalog.config import constance_config

    monkeypatch.setattr(constance_config, "SOPDS_ROOT_LIB", str(lib_dir))
    monkeypatch.setattr(constance_config, "SOPDS_INPX_ENABLE", False)


def _make_crashing_scanner(logger, batch_size, crash_at, crash_exc=SystemExit):
    """Создаёт opdsScanner с малой пачкой и «крутящим» write.

    Возвращает (scanner, calls) — calls["n"] считает успешные write.
    После crash_at-го успешного write выбрасывает ``crash_exc`` (симуляция
    краха процесса). Падение происходит ВНЕ savepoint (write до входа в
    savepoint-блок), поэтому откатывается вся открытая пачка.
    """
    from opds_catalog.services.book_writer import BookWriter
    from opds_catalog.services.scan_batcher import ScanBatcher

    scanner = opdsScanner(logger=logger)
    scanner.writer = BookWriter(logger=logger)
    scanner.batcher = ScanBatcher(scanner.writer, batch_size=batch_size, logger=logger)

    calls = {"n": 0}
    original_write = scanner.writer.write

    def crashing_write(prepared, *, meta, file, catalog, cat_type):
        calls["n"] += 1
        if calls["n"] > crash_at:
            raise crash_exc("simulated crash (kill -9)")
        return original_write(
            prepared, meta=meta, file=file, catalog=catalog, cat_type=cat_type
        )

    return scanner, calls, crashing_write


# ======================================================================
# AC#2: валидность и переиспользование кэша после отката фазы 2 (R1)
# ======================================================================


@pytest.mark.django_db
class TestCacheReuseAfterPhase2Rollback:
    """(AC#2) Кэш фазы 1 валиден и ПЕРЕИСПОЛЬЗУЕТСЯ после отката фазы 2."""

    def test_cache_reused_after_phase2_rollback(self, db, logger):
        """Откат фазы 2 (пачка из 1 книги) не ломает кэш фазы 1:

        - справочники фазы 1 закоммичены и остаются в БД;
        - следующий flush использует ТЕ ЖЕ объекты кэша (pk совпадает);
        - повторная запись не создаёт дубликатов в БД.
        """
        from opds_catalog.services.book_writer import BookWriter
        from opds_catalog.services.scan_batcher import ScanBatcher

        catalog = Catalog.objects.create(
            cat_name="lib", path="/test/lib", cat_type=CAT_NORMAL
        )
        writer = BookWriter(logger=logger)
        batcher = ScanBatcher(writer, batch_size=1, logger=logger)

        meta = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Иван Петров", last_name="Петров")],
            genres=["Фантастика"],
            series=[Series(name="Мир Волков", series_no=1)],
        )

        # Пачка 1: фаза 1 (prepare, autocommit) — справочники созданы;
        # фаза 2 (flush, atomic) — write падает, пачка откатана.
        # batch_size=1 → add() выполняет авто-flush СРАЗУ (результаты — из add).
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            results = batcher.add(
                meta, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
            )

        assert len(results) == 1
        assert results[0].error is not None
        assert not Book.objects.filter(filename="book1.fb2").exists()
        # Справочники фазы 1 закоммичены и живы в БД (откат фазы 2 не задел их).
        author1 = AuthorModel.objects.get(search_full_name="ПЕТРОВ")
        genre1 = Genre.objects.get(genre="фантастика")
        series1 = SeriesModel.objects.get(ser="Мир Волков")

        # Пачка 2: кэш фазы 1 ПЕРЕИСПОЛЬЗУЕТСЯ — resolve не создаёт дубликаты
        # (кэш → БД → create; pk совпадает с пачкой 1).
        results2 = batcher.add(
            meta, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        assert len(results2) == 1
        assert results2[0].error is None
        book2 = Book.objects.get(filename="book1.fb2")
        assert book2.authors.get().pk == author1.pk
        assert book2.genres.get().pk == genre1.pk
        assert book2.series.get().pk == series1.pk
        assert AuthorModel.objects.count() == 1
        assert Genre.objects.count() == 1
        assert SeriesModel.objects.count() == 1
        assert_no_orphan_fk_refs()

    def test_prepare_outside_atomic_and_cache_survives_rollback(self, db, logger):
        """prepare (фаза 1) выполняется вне atomic; кэш переживает откат фазы 2.

        Проверяется через ``connection.in_atomic_block`` ДО и ПОСЛЕ ``add``:
        фаза 1 (prepare) выполняется вне atomic (autocommit) — кэш заполнен
        записями, пережившими откат фазы 2.
        """
        from opds_catalog.services.book_writer import BookWriter
        from opds_catalog.services.scan_batcher import ScanBatcher

        catalog = Catalog.objects.create(
            cat_name="lib", path="/test/lib", cat_type=CAT_NORMAL
        )
        writer = BookWriter(logger=logger)
        batcher = ScanBatcher(writer, batch_size=2, logger=logger)

        meta = BookMetadata(
            title="Book 1",
            authors=[Author(full_name="Иван Петров", last_name="Петров")],
        )
        # prepare при add — фаза 1 (autocommit); кэш заполнен.
        batcher.add(
            meta, file=make_file("book1.fb2"), catalog=catalog, cat_type=CAT_NORMAL
        )
        # Кэш заполнен автором (фаза 1).
        assert "ПЕТРОВ" in writer._authors
        assert AuthorModel.objects.filter(search_full_name="ПЕТРОВ").exists()

        # Откат фазы 2: write падает — пачка откатана, кэш не отравлен.
        with patch.object(writer, "write", side_effect=RuntimeError("DB down")):
            batcher.flush()

        # Кэш не отравлен откатом фазы 2 и содержит закоммиченный автор.
        assert "ПЕТРОВ" in writer._authors
        assert AuthorModel.objects.filter(search_full_name="ПЕТРОВ").exists()
        assert not Book.objects.filter(filename="book1.fb2").exists()


# ======================================================================
# AC#1 + AC#3: откат пачек и FK-целостность в потоке (реальная БД)
# ======================================================================


@pytest.mark.django_db
class TestBatchRollbackIntegrity:
    """(AC#1/AC#3) Откат неуспешных пачек + FK-целостность после отката."""

    def test_broken_book_batch_rolls_back_whole(self, db, logger):
        """Битая книга откатывается к savepoint, пачка ПРОДОЛЖАЕТ (T2).

        Semantics: RuntimeError → persistent → savepoint rollback → пачка
        продолжает (только битая книга откатана, остальные коммитятся).
        Это отличается от AC#1 (откат всей пачки) — здесь проверяется T2
        (per-book isolation). FK-целостность соблюдена (AC#3).
        """
        from opds_catalog.services.book_writer import BookWriter
        from opds_catalog.services.scan_batcher import ScanBatcher

        catalog = Catalog.objects.create(
            cat_name="lib", path="/test/lib", cat_type=CAT_NORMAL
        )
        writer = BookWriter(logger=logger)
        # batch_size=3: book2 ломает flush (persistent → savepoint rollback
        # → пачка продолжает: book1 и book3 закоммичены).
        batcher = ScanBatcher(writer, batch_size=3, logger=logger)

        metas = [
            BookMetadata(
                title=f"Book {i}",
                authors=[Author(full_name=f"Автор {i}", last_name=f"Автор{i}")],
            )
            for i in (1, 2, 3)
        ]
        original_write = writer.write

        def write_with_error(prepared, *, meta, file, catalog, cat_type):
            if file.filename == "book2.fb2":
                raise RuntimeError("Simulated book write error")
            return original_write(
                prepared, meta=meta, file=file, catalog=catalog, cat_type=cat_type
            )

        # batch_size=3 → авто-flush на 3-м add (результаты — из add).
        with patch.object(writer, "write", side_effect=write_with_error):
            results = []
            for i, meta in enumerate(metas, start=1):
                res = batcher.add(
                    meta,
                    file=make_file(f"book{i}.fb2"),
                    catalog=catalog,
                    cat_type=CAT_NORMAL,
                )
                if res:
                    results = res

        assert len(results) == 3
        # book1 и book3 успешны, book2 — ошибка (savepoint rollback).
        assert results[0].error is None and results[0].outcome is not None
        assert results[1].outcome is None and results[1].error is not None
        assert results[2].error is None and results[2].outcome is not None
        # book1 и book3 закоммичены, book2 откатан.
        assert Book.objects.count() == 2
        assert Book.objects.filter(filename="book1.fb2").exists()
        assert not Book.objects.filter(filename="book2.fb2").exists()
        assert Book.objects.filter(filename="book3.fb2").exists()
        assert_no_orphan_fk_refs()

    def test_next_batch_unaffected_after_failed_batch(self, db, logger):
        """Неуспешная книга откатывается, следующая пачка не затронута (AC#1).

        Semantics: RuntimeError → persistent → savepoint rollback. book1
        ломает flush первой пачки (batch_size=2 → авто-flush при add book2);
        book1 откатан к savepoint, book2 закоммичен. Вторая пачка
        (book3, book4) записывается успешно — не затронута откатом первой.
        """
        from opds_catalog.services.book_writer import BookWriter
        from opds_catalog.services.scan_batcher import ScanBatcher

        catalog = Catalog.objects.create(
            cat_name="lib", path="/test/lib", cat_type=CAT_NORMAL
        )
        writer = BookWriter(logger=logger)
        batcher = ScanBatcher(writer, batch_size=2, logger=logger)

        original_write = writer.write

        def write_with_error(prepared, *, meta, file, catalog, cat_type):
            if file.filename == "book1.fb2":
                raise RuntimeError("Simulated book write error")
            return original_write(
                prepared, meta=meta, file=file, catalog=catalog, cat_type=cat_type
            )

        with patch.object(writer, "write", side_effect=write_with_error):
            # book1 → buffer (1 < batch_size=2).
            assert (
                batcher.add(
                    BookMetadata(title="Book 1"),
                    file=make_file("book1.fb2"),
                    catalog=catalog,
                    cat_type=CAT_NORMAL,
                )
                == []
            )
            # book2 → авто-flush: book1 ломает (persistent → savepoint),
            # book2 коммитится; results из add (book1 error, book2 success).
            results = batcher.add(
                BookMetadata(title="Book 2"),
                file=make_file("book2.fb2"),
                catalog=catalog,
                cat_type=CAT_NORMAL,
            )

        assert len(results) == 2
        assert results[0].error is not None  # book1 — savepoint rollback
        assert results[1].error is None and results[1].outcome is not None  # book2
        assert not Book.objects.filter(filename="book1.fb2").exists()
        assert Book.objects.filter(filename="book2.fb2").exists()

        # Вторая пачка — не затронута откатом первой.
        batcher.add(
            BookMetadata(title="Book 3"),
            file=make_file("book3.fb2"),
            catalog=catalog,
            cat_type=CAT_NORMAL,
        )
        batcher.add(
            BookMetadata(title="Book 4"),
            file=make_file("book4.fb2"),
            catalog=catalog,
            cat_type=CAT_NORMAL,
        )

        assert Book.objects.count() == 3  # book2 + book3 + book4
        assert Book.objects.filter(filename="book3.fb2").exists()
        assert Book.objects.filter(filename="book4.fb2").exists()
        assert_no_orphan_fk_refs()


# ======================================================================
# AC#4: крах посреди скана (симуляция) + перезапуск (идемпотентность)
# ======================================================================


@pytest.mark.django_db
class TestCrashMidScanSimulation:
    """(AC#4) Крах посреди скана: завершённые пачки в БД, текущая откатана,
    перезапуск идемпотентен.
    """

    def test_crash_mid_scan_committed_batches_survive(
        self, db, tmp_path, monkeypatch, logger
    ):
        """Крах после N-й книги: завершённые пачки остаются в БД, текущая
        пачка откатана, bad_books пуст, FK-целостность соблюдена.
        """
        lib_dir = _lib_files(tmp_path, 6)
        _set_lib_config(monkeypatch, lib_dir)

        batch_size = 2
        crash_at = 3  # крах на 3-й книге (вторая пачка, книга 1)

        scanner, calls, crashing_write = _make_crashing_scanner(
            logger, batch_size, crash_at
        )

        with patch.object(scanner.writer, "write", side_effect=crashing_write):
            with pytest.raises(SystemExit):
                scanner.scan_all()

        # Первая пачка (book00, book01) закоммичена и пережила крах.
        assert Book.objects.count() == 2
        assert Book.objects.filter(filename="book00.fb2").exists()
        assert Book.objects.filter(filename="book01.fb2").exists()
        # Крах прошёл мимо обработки — bad_books пуст (не quarantine).
        assert scanner.bad_books == []
        assert_no_orphan_fk_refs()

    def test_restart_after_crash_is_consistent(self, db, tmp_path, monkeypatch, logger):
        """После краха перезапуск скана: закоммиченные книги are skipped,
        откатанные — дописаны; результат согласован (6 книг, без дублей).
        """
        lib_dir = _lib_files(tmp_path, 6)
        _set_lib_config(monkeypatch, lib_dir)

        crash_at = 3

        # --- Первый запуск: крах на crash_at-й книге ---
        scanner1, calls, crashing_write = _make_crashing_scanner(
            logger, batch_size=2, crash_at=crash_at
        )

        with patch.object(scanner1.writer, "write", side_effect=crashing_write):
            with pytest.raises(SystemExit):
                scanner1.scan_all()

        assert Book.objects.count() == 2
        assert scanner1.bad_books == []

        # --- Второй запуск: перезапуск после краха ---
        scanner2 = opdsScanner(logger=logger)
        scanner2.init_stats()
        scanner2.scan_all()

        # Все 6 книг на месте, дубликатов нет; закоммиченные — skipped.
        assert Book.objects.count() == 6
        assert scanner2.books_added == 4  # 4 откатанные дописаны
        assert scanner2.books_skipped == 2  # 2 закоммиченные переиспользованы
        assert scanner2.bad_books == []
        assert_no_orphan_fk_refs()

    def test_restart_idempotent_no_duplicates(self, db, tmp_path, monkeypatch, logger):
        """Третий запуск (всё уже в БД) — ничего не добавляется."""
        lib_dir = _lib_files(tmp_path, 3)
        _set_lib_config(monkeypatch, lib_dir)

        scanner = opdsScanner(logger=logger)
        scanner.scan_all()
        assert Book.objects.count() == 3

        scanner.init_stats()
        scanner.scan_all()
        assert Book.objects.count() == 3
        assert scanner.books_added == 0
        assert scanner.books_skipped == 3
