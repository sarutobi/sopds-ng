# -*- coding: utf-8 -*-

import datetime
import logging
import os
import re
import time
import zipfile

from book_tools.format import create_bookfile
from opds_catalog import inpx_parser
from opds_catalog.config import catalog_config
from opds_catalog.constants import CAT_INP, CAT_INPX, CAT_NORMAL, CAT_ZIP
from opds_catalog.models import Counter
from opds_catalog.services import scanner
from opds_catalog.services.book_writer import BookWriter, FileSpec
from opds_catalog.services.inpx_adapter import to_book_metadata
from opds_catalog.services.scan_batcher import FlushResult, ScanBatcher
from opds_catalog.services.scan_errors import QuarantineEntry, ScanFatalError
from opds_catalog.utils import safe_log_str

#: Интервал троттлинга обновления вспомогательных счётчиков (авторы, серии,
#: жанры, каталоги) в процессе скана. Books-счётчик обновляется на каждом
#: flush без троттлинга (дешёвый точечный COUNT).
COUNTER_REFRESH_INTERVAL_SEC = 30.0


class opdsScanner:
    def __init__(self, logger=None, counter_interval=COUNTER_REFRESH_INTERVAL_SEC):
        if logger:
            self.logger = logger
        else:
            self.logger = logging.getLogger("scanner")
        self.writer = BookWriter(logger=self.logger)
        # Батчер транзакций скана (DEBT-CAT-06, T1): записи книг пишутся
        # пачками, каждая пачка — в отдельной transaction.atomic().
        self.batcher = ScanBatcher(self.writer, logger=self.logger)
        # Троттлинг обновления вспомогательных счётчиков (авторы, серии,
        # жанры, каталоги): books-счётчик обновляется на каждом flush,
        # остальные — не чаще чем раз в counter_interval секунд.
        self._counter_interval = counter_interval
        self._last_counters_refresh = 0.0
        self.init_stats()

    def init_stats(self) -> None:
        """Сброс статистических параметров"""
        self.logger.info("Сброс статистики")
        self.t1 = datetime.timedelta(seconds=time.time())
        self.t2 = self.t1
        self.t3 = self.t1
        self.books_added = 0
        self.books_skipped = 0
        self.books_deleted = 0
        self.arch_scanned = 0
        self.arch_skipped = 0
        self.bad_archives = 0
        # T4: bad_books — список сбойных записей (файл + причина + классификация)
        self.bad_books: list[QuarantineEntry] = []
        self.books_in_archives = 0

    def log_options(self) -> None:
        """Вывод в лог параметров контекста запуска сканера"""
        # TODO: Вынести это в вызывающий код
        self.logger.info(" ***** Starting sopds-scan...")
        self.logger.debug("OPTIONS SET")
        if catalog_config.ROOT_LIB is not None:
            self.logger.debug(f"root_lib = {catalog_config.ROOT_LIB}")
        if catalog_config.FB2_TO_EPUB_PATH is not None:
            self.logger.debug(f"fb2toepub = {catalog_config.FB2_TO_EPUB_PATH}")
        if catalog_config.FB2_TO_MOBI_PATH is not None:
            self.logger.debug(f"fb2tomobi = {catalog_config.FB2_TO_MOBI_PATH}")
        if catalog_config.TEMP_DIR is not None:
            self.logger.debug(f"temp_dir = {catalog_config.TEMP_DIR}")

    def _save_book_with_stats(self, meta, file_spec, cat, cat_type):
        """Буферизует книгу в ScanBatcher и обновляет статистику по записанным пачкам.

        Запись в БД откладывается до flush пачки (достижение размера пачки
        или явный ``flush()``); статистика обновляется только по записанным
        (скоммиченным) пачкам. Возвращает результаты flush, если добавление
        книги вызвало авто-flush, иначе пустой список.

        T4: fatal-ошибка (ScanFatalError) пробрасывается наверх (abort скана);
        прочие ошибки буферизации (persistent/transient) — в quarantine-список.
        """
        try:
            results = self.batcher.add(
                meta,
                file=file_spec,
                catalog=cat,
                cat_type=cat_type,
            )
        except ScanFatalError:
            # Fatal: abort скана — исключение наверх, статистику не трогаем.
            raise
        except Exception as err:
            self.logger.error(
                f"Error buffering book {safe_log_str(file_spec.filename)}: {err}"
            )
            self.bad_books.append(
                QuarantineEntry(
                    path=f"{file_spec.rel_path}/{file_spec.filename}",
                    reason=str(err),
                    kind="persistent",
                )
            )
            return []
        self._apply_batch_results(results)
        return results

    def _apply_batch_results(self, results: list[FlushResult]) -> None:
        """Обновляет общую статистику по результатам flush пачки.

        T4: сбойные записи попадают в quarantine-список (bad_books) с
        классификацией причины; успешные — books_added/books_skipped.

        T4-fix: записи с error != None уже в quarantine через drain_quarantine()
        и не добавляются сюда повторно (однократность учёта).

        После успешной записи пачки обновляет счётчики в таблице Counter:
        - books-счётчик — на каждом flush (точный COUNT, дёшево);
        - остальные счётчики (авторы, серии, жанры, каталоги) — с троттлингом
          по времени (COUNTER_REFRESH_INTERVAL_SEC), чтобы не гонять тяжёлые
          COUNT на каждой пачке из 1000+ книг.
        """
        has_written = False
        for result in results:
            if result.error is not None:
                # T4-fix: ошибка уже в quarantine через drain_quarantine(),
                # только логируем — не добавляем в bad_books повторно.
                self.logger.error(
                    f"Error saving book {safe_log_str(result.pending.file.filename)}: {result.error}"
                )
                continue
            outcome = result.outcome
            if outcome is None:
                continue
            if outcome.created:
                self.books_added += 1
                has_written = True
                if result.pending.cat_type != CAT_NORMAL:
                    self.books_in_archives += 1
                self.logger.info(
                    f"Book {safe_log_str(result.pending.file.filename)} added to database."
                )
            else:
                self.books_skipped += 1
                self.logger.info(
                    f"Book {safe_log_str(result.pending.file.filename)} already in database."
                )

        # Обновление счётчиков после успешной записи новых книг пачки.
        # Skipped-книги (уже в БД) не меняют количество — счётчик не трогаем.
        if has_written:
            self._refresh_counters()

    def _refresh_counters(self) -> None:
        """Обновляет счётчики в таблице Counter после записи пачки.

        Books-счётчик обновляется всегда (точный COUNT, дёшево).
        Остальные счётчики (авторы, серии, жанры, каталоги) — с троттлингом
        по времени (COUNTER_REFRESH_INTERVAL_SEC), чтобы не гонять тяжёлые
        COUNT на каждой пачке.

        Ошибка обновления не роняет скан (warn в лог).
        """
        try:
            # Books-счётчик — всегда (точный COUNT по индексированной таблице).
            Counter.objects.refresh_books()

            # Остальные счётчики — с троттлингом по времени.
            now = time.time()
            if now - self._last_counters_refresh >= self._counter_interval:
                Counter.objects.update_known_counters()
                self._last_counters_refresh = now
        except Exception as err:
            # Ошибка обновления счётчиков не должна ронять скан.
            self.logger.warning(f"Failed to refresh counters: {err}")

    def flush(self) -> list[FlushResult]:
        """Сбрасывает накопленный буфер батчера в БД и обновляет статистику.

        Вызывается в конце ``scan_all`` (финальный flush остатка) и на
        границах архивов (``processzip``/``processinpx``); при прямых
        вызовах ``processfile``/``processzip`` вне полного скана запись
        становится видимой только после явного ``flush()``.

        T4: fatal-ошибка (ScanFatalError) пробрасывается наверх (abort скана).
        Quarantine-список батчера (persistent/transient с исчерпанием retry)
        переносится в ``bad_books`` вызывающего кода.

        T4-fix: quarantine переносится ОДИН раз через drain_quarantine(),
        чтобы повторные flush() не дублировали записи.
        """
        results = self.batcher.flush()
        # T4-fix: drain_quarantine() переносит записи и очищает _quarantine,
        # чтобы повторные flush() не добавляли дубликаты в bad_books.
        self.bad_books.extend(self.batcher.drain_quarantine())
        self._apply_batch_results(results)
        return results

    def write_quarantine_log(self) -> None:
        """Выгружает quarantine-список сбойных записей в лог (T4).

        Список собирается в ``ScanBatcher.quarantine`` (persistent-ошибки
        и transient-ошибки с исчерпанием retry) и в ``bad_books``
        (ошибки парсинга/буферизации). Метод вызывается в конце ``scan_all``
        после финального flush; список НЕ очищается — вызывающий код может
        использовать его для статистики.
        """
        if not self.bad_books:
            return
        self.logger.warning(
            f"Quarantine: {len(self.bad_books)} сбойных записей "
            f"(persistent/transient с исчерпанием retry):"
        )
        for entry in self.bad_books:
            self.logger.warning(f"  - {entry.path} [{entry.kind}]: {entry.reason}")

    def log_stats(self) -> None:
        """Вывод в лог статистики работы сканера"""
        # TODO: Вынести это в вызывающий код
        self.t2 = datetime.timedelta(seconds=time.time())
        self.logger.info("Books added      : " + str(self.books_added))
        self.logger.info("Books skipped    : " + str(self.books_skipped))
        # T4: bad_books — список сбойных записей (quarantine).
        self.logger.info("Bad books        : " + str(len(self.bad_books)))
        if catalog_config.DELETE_LOGICAL:
            self.logger.info("Books deleted    : " + str(self.books_deleted))
        else:
            self.logger.info("Books DB entries deleted : " + str(self.books_deleted))
        self.logger.info("Books in archives: " + str(self.books_in_archives))
        self.logger.info("Archives scanned : " + str(self.arch_scanned))
        self.logger.info("Archives skipped : " + str(self.arch_skipped))
        self.logger.info("Bad archives     : " + str(self.bad_archives))

        t = self.t2 - self.t1
        seconds = t.seconds % 60
        minutes = ((t.seconds - seconds) // 60) % 60
        hours = t.seconds // 3600
        self.logger.info(
            "Time estimated:"
            + str(hours)
            + " hours, "
            + str(minutes)
            + " minutes, "
            + str(seconds)
            + " seconds."
        )

    def scan_all(self):
        """Запуск сканирования библиотеки"""
        self.init_stats()
        self.log_options()
        self.inp_cat = None
        self.zip_file = None
        self.rel_path = None

        scanner.avail_check_prepare()

        self.logger.debug(f"ZipScan: {catalog_config.ZIP_SCAN_ENABLED}")
        for full_path, dirs, files in os.walk(
            catalog_config.ROOT_LIB, followlinks=True
        ):
            # Сортировка для детерминированного порядка обхода (Task B/C)
            dirs.sort()
            files.sort()
            # Если разрешена обработка inpx, то при нахождении inpx обрабатываем его и прекращаем обработку текущего каталога
            if catalog_config.INPX_ENABLED:
                inpx_files = [
                    inpx for inpx in files if re.match(".*(.inpx|.INPX)$", inpx)
                ]
                # Пропускаем обработку файлов в текущем каталоге, если найдены inpx
                if inpx_files:
                    for inpx_file in inpx_files:
                        file = os.path.join(full_path, inpx_file)
                        self.processinpx(inpx_file, full_path, file)
                    continue

            for name in files:
                file = os.path.join(full_path, name)
                (n, e) = os.path.splitext(name)
                if e.lower() == ".zip":
                    if catalog_config.ZIP_SCAN_ENABLED:
                        self.logger.info(f"Process zip file {safe_log_str(file)}")
                        self.processzip(name, full_path, file)
                else:
                    self.logger.debug(f"Process regular file {safe_log_str(file)}")
                    file_size = os.path.getsize(file)
                    self.processfile(name, full_path, file, None, 0, file_size)

        # Финальный flush остатка буфера: незакоммиченные записи пачки
        # должны попасть в БД до удаления недоступных книг.
        self.flush()

        # T4: выгрузка quarantine-списка в лог (после финального flush,
        # до удаления недоступных книг — bad_books нужен для статистики).
        self.write_quarantine_log()

        self.books_deleted = scanner.books_del_phisical()

        # После удаления недоступных книг — финальный принудительный пересчёт
        # всех счётчиков: books-счётчик мог остаться завышенным (троттлинг
        # не сработал после последней пачки), остальные — устарели.
        try:
            Counter.objects.update_known_counters()
        except Exception as err:
            self.logger.warning(f"Failed to refresh counters after deletion: {err}")

        self.log_stats()

    def _get_inp_rel_path(self, inpx_path: str, inp_name: str) -> str:
        """Единая точка расчета относительного пути для INP файла."""
        return os.path.relpath(
            os.path.join(inpx_path, inp_name), catalog_config.ROOT_LIB
        )

    def inpskip_callback(self, inpx, inp_file, inp_size) -> int:
        """Проверка необходимости обработки найденного inxp файла
        :inpx: найденный файл
        :inp_file:
        :inp_size: размер inp файла

        :returns: 0 если файл требуется обработать, 1 если обработка не требуется
        """
        rel_path = self._get_inp_rel_path(inpx, inp_file)

        if catalog_config.INPX_SKIP_UNCHANGED and scanner.archive_skip(
            rel_path, inp_size, depth=1
        ):
            self.logger.info(
                f"INP metafile {safe_log_str(inp_file)} not changed, skipping."
            )
            result = 1
        else:
            self.inp_cat = scanner.addcattree(rel_path, CAT_INPX, inp_size)
            self.logger.info(
                f"INP metafile {safe_log_str(inp_file)} stored as catalog {self.inp_cat}"
            )
            result = 0

        return result

    def inpx_callback(self, inpx, inp, meta_data, rel_path):
        self.logger.info(
            f"Append book {safe_log_str(meta_data[inpx_parser.sTitle])} to database"
        )

        rel_path_current = os.path.join(rel_path, meta_data[inpx_parser.sFolder])
        self.logger.debug(f"Library book path is {rel_path_current}")

        # Используем BookWriter вместо legacy scanner.findbook/addbook
        from opds_catalog.services.book_writer import FileSpec

        file_spec = FileSpec(
            path=rel_path_current,
            filename=f"{meta_data[inpx_parser.sFile]}.{meta_data[inpx_parser.sExt]}",
            rel_path=rel_path_current,
            extension=meta_data[inpx_parser.sExt],
            file_size=int(meta_data[inpx_parser.sSize])
            if meta_data[inpx_parser.sSize]
            else 0,
        )

        # Создаем метаданные через адаптер
        meta = to_book_metadata(meta_data, rel_path)

        # Создаем каталог для книги (в соответствии с legacy-логикой)
        cat = scanner.addcattree(rel_path_current, CAT_INP)

        # Сохраняем книгу и обновляем статистику
        self._save_book_with_stats(
            meta,
            file_spec=file_spec,
            cat=cat,
            cat_type=CAT_INP,
        )

    def processinpx(self, name, full_path, file):
        self.logger.info(f"Start processing INPX file {safe_log_str(name)}")
        self.logger.debug(f"Full path =  {safe_log_str(full_path)}")

        rel_file = os.path.relpath(file, catalog_config.ROOT_LIB)
        inpx_size = os.path.getsize(file)
        if catalog_config.INPX_SKIP_UNCHANGED and scanner.archive_skip(
            rel_file, inpx_size, depth=2
        ):
            self.logger.info(f"INPX file {safe_log_str(file)} is not changed. Skipping")
        else:
            self.logger.info(f"Create catalog for INPX file {safe_log_str(file)}")
            scanner.addcattree(rel_file, CAT_INPX, inpx_size)
            inpx = inpx_parser.Inpx(file, self.inpx_callback, self.inpskip_callback)
            # FIXME: Неизвестные атрибуты inpx_parser
            inpx.INPX_TEST_ZIP = catalog_config.INPX_TEST_ZIP
            inpx.INPX_TEST_FILES = catalog_config.INPX_TEST_FILES

            # Обертка для передачи rel_path в callback (Task 2.1)
            # Мы получаем rel_path из inpskip_callback, но Inpx.parse вызывает callback
            # с фиксированным числом аргументов. Чтобы передать rel_path,
            # мы можем либо использовать замыкание, либо модифицировать Inpx.parse.
            # Но проще всего — обернуть callback.

            # В Inpx.parse() вызывается append_callback(self.inpx_file, inp_name, meta_data)
            # Нам нужно добавить четвертый аргумент.
            # Поскольку we cannot easily change Inpx.parse without changing the class,
            # we will use a wrapper that gets the current rel_path.

            # Однако, в Inpx.parse() путь к текущему .inp файлу известен.
            # Чтобы избежать зависимости от мутируемого self.rel_path,
            # мы создаем локальный callback для каждого .inp файла.

            def wrapped_callback(inpx_file, inp_name, meta_data):
                # Вычисляем rel_path для текущего .inp файла через единую функцию
                current_rel_path = self._get_inp_rel_path(inpx_file, inp_name)
                return self.inpx_callback(
                    inpx_file, inp_name, meta_data, current_rel_path
                )

            inpx = inpx_parser.Inpx(file, wrapped_callback, self.inpskip_callback)
            inpx.INPX_TEST_ZIP = catalog_config.INPX_TEST_ZIP
            inpx.INPX_TEST_FILES = catalog_config.INPX_TEST_FILES
            inpx.parse()
            # Граница архива: сбрасываем накопленные записи INPX пачкой.
            self.flush()

    def processzip(self, name, full_path, file):
        self.logger.info(f"Start processing zipfile {safe_log_str(name)}")
        self.logger.debug(f"File directory: {safe_log_str(full_path)}")
        self.logger.debug(f"Full file path: {safe_log_str(file)}")
        rel_file = os.path.relpath(file, catalog_config.ROOT_LIB)
        zsize = os.path.getsize(file)
        if scanner.archive_skip(rel_file, zsize, depth=0):
            self.arch_skipped += 1
            self.logger.info(
                f"Skip ZIP archive {safe_log_str(rel_file)}. Already scanned."
            )
        else:
            # TODO:Обработка файлов в ФС должна быть описана в одном месте
            self.logger.info(f"Process ZIP archive {safe_log_str(rel_file)}")
            zip_process_error = 0
            try:
                z = zipfile.ZipFile(file, "r", allowZip64=True)
                filelist = z.namelist()
                cat = scanner.addcattree(rel_file, CAT_ZIP, zsize)
                for n in filelist:
                    try:
                        file_size = z.getinfo(n).file_size
                        bookfile = z.open(n)
                        self.processfile(n, file, bookfile, cat, CAT_ZIP, file_size)
                        bookfile.close()
                    except zipfile.BadZipFile as e:
                        self.logger.warning(
                            f"Error processing  book file '{n}' in ZIP file '{file}': {e}"
                        )
                        zip_process_error = 1
                z.close()
                self.arch_scanned += 1
            except zipfile.BadZipFile as e:
                self.logger.error(
                    f"Error while read ZIP archive. File {file} corrupt: {e}"
                )
                zip_process_error = 1
            self.bad_archives += zip_process_error
            # Граница архива: сбрасываем накопленные записи ZIP пачкой.
            self.flush()

    def processfile(self, name, full_path, file, cat, archive=0, file_size=0):
        self.logger.info(f"Start processing file {safe_log_str(name)}")
        self.logger.debug(f"File directory: {safe_log_str(full_path)}")
        self.logger.debug(f"File path: {safe_log_str(file)}")
        self.logger.debug(f"Catalog type: {cat}")
        self.logger.debug(f"Archive: {archive}")
        self.logger.debug(f"File size: {file_size}")
        (n, e) = os.path.splitext(name)
        if e.lower() in catalog_config.BOOK_EXTENSIONS:
            rel_path = os.path.relpath(full_path, catalog_config.ROOT_LIB)
            self.logger.debug(
                f"Attempt to add book {safe_log_str(rel_path + '/' + name)}"
            )
            try:
                # Используем BookWriter для проверки существования книги
                # Мы создаем FileSpec для предварительной проверки
                file_spec = FileSpec(
                    path=rel_path,
                    filename=name,
                    rel_path=rel_path,
                    extension=e[1:],
                    file_size=file_size,
                )

                if self.writer.exists(file_spec):
                    self.books_skipped += 1
                    self.logger.info(
                        f"Book {safe_log_str(rel_path + '/' + name)} already in database."
                    )
                    return

                self.logger.info(f"Book {safe_log_str(name)} is new")
                if archive == 0:
                    self.logger.info(f"Add new catalog {safe_log_str(rel_path)}")
                    cat = scanner.addcattree(rel_path, archive)

                try:
                    self.logger.info(
                        f"Extracting book metadata from {safe_log_str(name)}"
                    )
                    book_data = create_bookfile(file, name)
                except Exception as err:
                    book_data = None
                    self.logger.error(
                        f"{safe_log_str(rel_path)} - {safe_log_str(name)} book parse error, skipping. Error was: {err}"
                    )
                    # T4: сбой парсинга — в quarantine-список.
                    self.bad_books.append(
                        QuarantineEntry(
                            path=f"{rel_path}/{name}",
                            reason=str(err),
                            kind="persistent",
                        )
                    )

                if book_data:
                    # Прямая передача DTO из create_bookfile в BookWriter.save_book
                    self._save_book_with_stats(
                        book_data,
                        file_spec=file_spec,
                        cat=cat,
                        cat_type=archive if archive != 0 else CAT_NORMAL,
                    )

            except UnicodeEncodeError as err:
                self.logger.error(
                    f"{rel_path} - {name} book UnicodeEncodeError error, skipping. Error was: {err}"
                )
                # T4: ошибка кодировки — в quarantine-список.
                self.bad_books.append(
                    QuarantineEntry(
                        path=f"{rel_path}/{name}",
                        reason=str(err),
                        kind="persistent",
                    )
                )

            except Exception as err:
                self.logger.error(
                    f"{rel_path} - {name} book error, skipping. Error was: {err}"
                )
                # T4: ошибка буферизации/записи — в quarantine-список.
                self.bad_books.append(
                    QuarantineEntry(
                        path=f"{rel_path}/{name}",
                        reason=str(err),
                        kind="persistent",
                    )
                )
