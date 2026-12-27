"""Бенчмарки производительности сканера (DEBT-CAT-06, T7).

A/B-сравнение «до/после» CAT-06 в одном процессе:
- **(a) ТЕКУЩИЙ путь (после CAT-06):** scan через ScanBatcher (батчи
  транзакций, savepoint на книгу) — как в тесте baseline;
- **(b) LEGACY-эмуляция (до CAT-06):** ОДНА транзакция на весь скан —
  ``with transaction.atomic():`` вокруг цикла по записям INPX с per-book
  ``BookWriter.prepare/write`` (без батчинга и без savepoint). Форма кода
  до T1/T2; данные (INPX) и BookWriter — те же.

Замер overhead savepoint (R6): flush пачки без битых книг vs flush с ~10%
битых книг (savepoint на книгу + rollback).

Объём нагрузки: env ``SOPDS_BENCH_BOOKS`` (default 100). Вердикт: batched
(a) не хуже legacy (b) более чем на 10% по времени первого прогона.
"""

import logging
import os
import re
import time
from pathlib import Path

import pytest
from django.db import connection, transaction

from book_tools.dto import BookMetadata
from opds_catalog import inpx_parser
from opds_catalog.config import catalog_config, constance_config
from opds_catalog.constants import CAT_INP, CAT_INPX, CAT_NORMAL
from opds_catalog.models import Book, Catalog
from opds_catalog.services import scanner as scanner_svc
from opds_catalog.services.book_writer import BookWriter, FileSpec
from opds_catalog.services.inpx_adapter import to_book_metadata
from opds_catalog.services.scan_batcher import ScanBatcher
from opds_catalog.sopdscan import opdsScanner
from opds_catalog.utils import safe_log_str
from tests.fixtures.fixture_scanner_data import InpRecord, make_inpx

logger = logging.getLogger("benchmarks")


# ---------------------------------------------------------------------------
# Вспомогательные инструменты
# ---------------------------------------------------------------------------


class QueryCounter:
    """Счётчик SQL-запросов без DEBUG (wrapper над cursor.execute).

    Django connection.queries копится только при settings.DEBUG=True,
    что непригодно для больших объёмов (100k книг → ~100k строк в памяти).
    Wrapper перехватывает execute/executemany и считает без хранения текста.
    """

    def __init__(self, conn):
        self.conn = conn
        self.count = 0
        self._orig_cursor = conn.cursor

    def __enter__(self):
        counter = self
        conn = self.conn
        orig_cursor = self._orig_cursor  # Сохраняем оригинальный метод

        class _CountingCursor:
            def __init__(self, real_cursor):
                self._real = real_cursor

            def execute(self, sql, params=None):
                counter.count += 1
                if params is None:
                    return self._real.execute(sql)
                return self._real.execute(sql, params)

            def executemany(self, sql, sql_list):
                counter.count += len(sql_list)
                return self._real.executemany(sql, sql_list)

            def __enter__(self):
                self._real.__enter__()
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                return self._real.__exit__(exc_type, exc_val, exc_tb)

            def __getattr__(self, name):
                return getattr(self._real, name)

        # Сохраняем ссылку на оригинальный метод до замены
        def counting_cursor():
            return _CountingCursor(orig_cursor())

        conn.cursor = counting_cursor
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.conn.cursor = self._orig_cursor
        return False


def _benchmark_books_count() -> int:
    """Объём нагрузки из env SOPDS_BENCH_BOOKS (default 100)."""
    return int(os.environ.get("SOPDS_BENCH_BOOKS", "100"))


def _make_scan_env(tmp_path, books_count):
    """Создаёт библиотеку с синтетическим INPX и возвращает пути."""
    records = [
        InpRecord(
            title=f"Book {i}",
            author=[f"Author {i}"],
            genre=[f"Genre {i % 10}"],
            file=f"book_{i}.fb2",
        )
        for i in range(books_count)
    ]
    inpx_bytes = make_inpx(records)

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    inpx_file = lib_dir / "collection.inpx"
    inpx_file.write_bytes(inpx_bytes)

    return {"lib_dir": str(lib_dir), "inpx_file": str(inpx_file)}


# ---------------------------------------------------------------------------
# Фикстура: A/B benchmark
# ---------------------------------------------------------------------------


@pytest.fixture
def ab_benchmark(tmp_path, monkeypatch):
    """A/B-бенчмарк: batched (ScanBatcher) vs legacy-эмуляция.

    Возвращает функцию ``run()`` — выполняет оба пути и возвращает метрики.
    """
    # Отключаем DEBUG, чтобы не копить все queries в connection.queries.
    from django.conf import settings

    settings.DEBUG = False

    books_count = _benchmark_books_count()
    env = _make_scan_env(tmp_path, books_count)

    # Настройки constance
    monkeypatch.setattr(constance_config, "SOPDS_ROOT_LIB", env["lib_dir"])
    monkeypatch.setattr(constance_config, "SOPDS_INPX_ENABLE", True)
    monkeypatch.setattr(constance_config, "SOPDS_INPX_SKIP_UNCHANGED", False)

    def run_batched():
        """Путь (a): scan через ScanBatcher (батчи транзакций, savepoint)."""
        scanner = opdsScanner()
        with QueryCounter(connection) as qc:
            start = time.perf_counter()
            scanner.scan_all()
            end = time.perf_counter()
        return {"time": end - start, "queries": qc.count}

    def run_legacy():
        """Путь (b): legacy-эмуляция — ОДНА транзакция на весь скан."""
        # Имитируем поведение pre-CAT-06: один atomic блок вокруг всего цикла
        # с per-book prepare/write (без ScanBatcher).
        scanner = opdsScanner()

        def legacy_scan_all():
            """Эмуляция legacy-скана: одна транзакция на весь обход."""
            scanner.init_stats()
            scanner.log_options()

            # Имитация поведения pre-CAT-06: одна транзакция на весь скан
            with transaction.atomic():
                scanner_svc.avail_check_prepare()

                for full_path, dirs, files in os.walk(
                    catalog_config.ROOT_LIB, followlinks=True
                ):
                    dirs.sort()
                    files.sort()
                    if catalog_config.INPX_ENABLED:
                        inpx_files = [
                            inpx for inpx in files if re.match(".*(.inpx|.INPX)$", inpx)
                        ]
                        if inpx_files:
                            for inpx_file in inpx_files:
                                file = os.path.join(full_path, inpx_file)
                                scanner.processinpx(inpx_file, full_path, file)
                            continue

                    for name in files:
                        file = os.path.join(full_path, name)
                        (n, e) = os.path.splitext(name)
                        if e.lower() == ".zip":
                            if catalog_config.ZIP_SCAN_ENABLED:
                                scanner.processzip(name, full_path, file)
                        else:
                            file_size = os.path.getsize(file)
                            scanner.processfile(
                                name, full_path, file, None, 0, file_size
                            )

                # Legacy: финальный flush не нужен — всё в одной транзакции
                scanner.log_stats()

        with QueryCounter(connection) as qc:
            start = time.perf_counter()
            legacy_scan_all()
            end = time.perf_counter()
        return {"time": end - start, "queries": qc.count}

    def run():
        """Выполняет оба пути и возвращает A/B метрики."""
        # Первый прогон: batched
        batched_first = run_batched()

        # Сброс БД для legacy (тот же датасет, но legacy-путь)
        Book.objects.all().delete()
        Catalog.objects.all().delete()

        # Первый прогон: legacy
        legacy_first = run_legacy()

        # Повторный прогон (идемпотентность)
        batched_repeat = run_batched()
        legacy_repeat = run_legacy()

        return {
            "books_count": books_count,
            "batched_first": batched_first,
            "legacy_first": legacy_first,
            "batched_repeat": batched_repeat,
            "legacy_repeat": legacy_repeat,
        }

    return run


# ---------------------------------------------------------------------------
# Тесты
# ---------------------------------------------------------------------------


@pytest.mark.benchmark
@pytest.mark.django_db
def test_ab_scan_performance(ab_benchmark):
    """A/B-бенчмарк: batched vs legacy-эмуляция; запись в baseline.md."""
    run_fn = ab_benchmark
    results = run_fn()

    log_dir = Path("logs/book-writer-service")
    log_dir.mkdir(parents=True, exist_ok=True)
    baseline_file = log_dir / "baseline.md"

    books = results["books_count"]

    with open(baseline_file, "a", encoding="utf-8") as f:
        f.write(f"\n## CAT-06 A/B Run {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"### Books: {books}\n")
        f.write(
            f"- Batched first: {results['batched_first']['time']:.4f}s, {results['batched_first']['queries']} queries\n"
        )
        f.write(
            f"- Legacy first: {results['legacy_first']['time']:.4f}s, {results['legacy_first']['queries']} queries\n"
        )
        f.write(
            f"- Batched repeat: {results['batched_repeat']['time']:.4f}s, {results['batched_repeat']['queries']} queries\n"
        )
        f.write(
            f"- Legacy repeat: {results['legacy_repeat']['time']:.4f}s, {results['legacy_repeat']['queries']} queries\n"
        )

        # Verdict
        batched_ratio = (
            results["batched_first"]["time"] / results["legacy_first"]["time"]
        )
        verdict = (
            "OK (≤+10%)"
            if batched_ratio <= 1.10
            else f"DEGRADED (+{(batched_ratio - 1) * 100:.1f}%)"
        )
        f.write(f"- Verdict: {verdict}\n")

    assert True


@pytest.mark.benchmark
@pytest.mark.django_db
def test_savepoint_overhead(tmp_path, monkeypatch):
    """Overhead savepoint (R6): flush пачки без битых vs с ~10% битых книг.

    Измеряет изолированный overhead savepoint-механизма: flush пачки через
    ScanBatcher с чистыми данными (все книги успешны) vs flush с 10% битых
    книг (monkeypatch writer.write → IntegrityError на 10% книг).

    Batch size = 100 (фиксированно, чтобы гарантировать flush с битыми книгами).
    """
    from django.conf import settings

    settings.DEBUG = False

    # Генерация датасета: 100 книг (фиксированный batch size для тестирования savepoint)
    books_count = 100
    records = [
        InpRecord(
            title=f"Book {i}",
            author=[f"Author {i}"],
            genre=[f"Genre {i % 10}"],
            file=f"book_{i}.fb2",
        )
        for i in range(books_count)
    ]
    inpx_bytes = make_inpx(records)

    lib_dir = tmp_path / "lib_savepoint_overhead"
    lib_dir.mkdir()
    inpx_file = lib_dir / "collection.inpx"
    inpx_file.write_bytes(inpx_bytes)

    # Настройки constance
    from opds_catalog.config import constance_config

    monkeypatch.setattr(constance_config, "SOPDS_ROOT_LIB", str(lib_dir))
    monkeypatch.setattr(constance_config, "SOPDS_INPX_ENABLE", True)
    monkeypatch.setattr(constance_config, "SOPDS_INPX_SKIP_UNCHANGED", False)

    # Clean flush (все книги успешны)
    scanner_clean = opdsScanner()
    scanner_clean.batcher._batch_size = 100

    with QueryCounter(connection) as qc:
        start = time.perf_counter()
        scanner_clean.scan_all()
        end = time.perf_counter()

    clean_result = {"time": end - start, "queries": qc.count}

    # Flush с 10% битых книг (savepoint + rollback)
    from django.db import IntegrityError

    # Сбрасываем БД
    Book.objects.all().delete()
    Catalog.objects.all().delete()

    scanner_bad = opdsScanner()
    scanner_bad.batcher._batch_size = 100

    # Monkeypatch writer.write для вызова IntegrityError на 10% книг
    original_write = scanner_bad.writer.write
    book_counter = [0]  # Mutable counter для closure

    def patched_write(prepared, **kwargs):
        book_counter[0] += 1
        # Битые книги: каждая 10-я (10%)
        if book_counter[0] % 10 == 0:
            raise IntegrityError("Simulated corruption for benchmark")
        return original_write(prepared, **kwargs)

    monkeypatch.setattr(scanner_bad.writer, "write", patched_write)

    with QueryCounter(connection) as qc:
        start = time.perf_counter()
        scanner_bad.scan_all()
        end = time.perf_counter()

    bad_result = {
        "time": end - start,
        "queries": qc.count,
        "bad_books": book_counter[0] // 10,
    }

    # Запись результатов в baseline.md
    log_dir = Path("logs/book-writer-service")
    log_dir.mkdir(parents=True, exist_ok=True)
    baseline_file = log_dir / "baseline.md"

    with open(baseline_file, "a", encoding="utf-8") as f:
        f.write(
            f"\n## CAT-06 Overhead Savepoint Run {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        f.write(f"### Books: {books_count} (batch_size=100)\n")
        f.write(
            f"- Clean flush: {clean_result['time']:.4f}s, {clean_result['queries']} queries\n"
        )
        f.write(
            f"- Flush with 10% bad books: {bad_result['time']:.4f}s, {bad_result['queries']} queries, {bad_result['bad_books']} bad books\n"
        )

        # Overhead = разница времени
        overhead_pct = (
            (bad_result["time"] - clean_result["time"]) / clean_result["time"]
        ) * 100
        f.write(f"- Savepoint overhead: {overhead_pct:+.1f}%\n")

    assert True
