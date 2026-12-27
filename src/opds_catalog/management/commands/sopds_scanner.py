import logging
import os
import signal
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from django.conf import settings as main_settings
from django.core.management.base import BaseCommand
from django.db import connection, connections

# from opds_catalog.settings import SCANNER_LOG, SCAN_SHED_DAY, SCAN_SHED_DOW, SCAN_SHED_HOUR, SCAN_SHED_MIN, LOGLEVEL, SCANNER_PID
from opds_catalog import settings
from opds_catalog.config import catalog_config
from opds_catalog.db_utils import seed_constance_defaults
from opds_catalog.models import Counter
from opds_catalog.sopdscan import opdsScanner


class Command(BaseCommand):
    help = "Scan Books Collection."
    scan_is_active = False

    def add_arguments(self, parser):
        parser.add_argument("command", help="Use [ scan | start | stop | restart ]")
        parser.add_argument(
            "--verbose",
            action="store_true",
            dest="verbose",
            default=False,
            help="Set verbosity level for books collection scan.",
        )
        parser.add_argument(
            "--daemon",
            action="store_true",
            dest="daemonize",
            default=False,
            help="Daemonize server",
        )

    def handle(self, *args, **options):
        self.pidfile = os.path.join(
            main_settings.BASE_DIR, catalog_config.SCANNER_PID_FILE
        )
        action = options["command"]
        self.logger = logging.getLogger("")
        self.logger.setLevel(logging.DEBUG)
        formatter = logging.Formatter("%(asctime)s %(levelname)-8s %(message)s")

        if settings.LOGLEVEL != logging.NOTSET:
            # Создаем обработчик для записи логов в файл
            fh = logging.FileHandler(catalog_config.SCANNER_LOG_FILE)
            fh.setLevel(settings.LOGLEVEL)
            fh.setFormatter(formatter)
            self.logger.addHandler(fh)

        if options["verbose"]:
            # Создадим обработчик для вывода логов на экран с максимальным уровнем вывода
            ch = logging.StreamHandler()
            ch.setLevel(logging.DEBUG)
            ch.setFormatter(formatter)
            self.logger.addHandler(ch)

        if options["daemonize"] and (action in ["start", "scan"]):
            if sys.platform == "win32":
                self.stdout.write("On Windows platform Daemonize not working.")
            else:
                daemonize()

        if action == "scan":
            self.stdout.write("Startup once book-scan.")
            self.scan()
            self.stdout.write("Complete book-scan.")
        elif action == "start":
            self.start()
        elif action == "stop":
            pid = open(self.pidfile, "r").read()
            self.stop(pid)
        elif action == "restart":
            pid = open(self.pidfile, "r").read()
            self.restart(pid)

    def scan(self):
        if self.scan_is_active:
            self.stdout.write("Scan process already active. Skip current job.")
            return

        self.logger.info("Starting scanner process")
        self.logger.debug("Setting lock flag")
        self.scan_is_active = True

        self.logger.debug("Actualizing connection")
        if connection.connection and not connection.is_usable():
            del connections._connections.default

        self.logger.debug("Creating scanner object")
        scanner = opdsScanner(self.logger)
        # Материализуем строки constance до начала долгой транзакции скана:
        # иначе первые вставки дефолтов попадут в нее и заблокируют
        # веб-запросы, читающие те же ключи
        seed_constance_defaults()

        # Прогрев кэша выполняется ВНЕ транзакции (design §4, ADR-005)
        # Это позволяет избежать длительных read-lock в Postgres
        self.logger.info("Warming up BookWriter cache outside transaction...")
        from opds_catalog.services.snapshot import DbSnapshotSource

        scanner.writer.warmup(DbSnapshotSource())

        # Скан коммитит пачками через ScanBatcher (DEBT-CAT-06, T1):
        # каждая пачка — своя transaction.atomic(), внешней транзакции
        # на весь scan_all больше нет.
        scanner.scan_all()
        self.logger.debug("Updating library statistics")
        # Счётчики уже обновлены в процессе скана (после каждой пачки)
        # и финально после удаления недоступных книг в scan_all.
        # Оставленный вызов update_known_counters() здесь — резервный
        # на случай, если scan_all завершился аварийно до финального flush.
        Counter.objects.update_known_counters()
        self.logger.debug("Releasing lock")
        self.scan_is_active = False

    def update_shedule(self):
        self.SCAN_SHED_DAY = catalog_config.SCAN_SHED_DAY
        self.SCAN_SHED_DOW = catalog_config.SCAN_SHED_DOW
        self.SCAN_SHED_HOUR = catalog_config.SCAN_SHED_HOUR
        self.SCAN_SHED_MIN = catalog_config.SCAN_SHED_MIN
        self.stdout.write(
            "Reconfigure scheduled book-scan (min=%s, hour=%s, day_of_week=%s, day=%s)."
            % (
                self.SCAN_SHED_MIN,
                self.SCAN_SHED_HOUR,
                self.SCAN_SHED_DOW,
                self.SCAN_SHED_DAY,
            )
        )
        self.sched.reschedule_job(
            "scan",
            trigger="cron",
            day=self.SCAN_SHED_DAY,
            day_of_week=self.SCAN_SHED_DOW,
            hour=self.SCAN_SHED_HOUR,
            minute=self.SCAN_SHED_MIN,
        )

    def check_settings(self):
        if connection.connection and not connection.is_usable():
            del connections._connections.default
        settings.constance_update_all()
        if not (
            self.SCAN_SHED_MIN == catalog_config.SCAN_SHED_MIN
            and self.SCAN_SHED_HOUR == catalog_config.SCAN_SHED_HOUR
            and self.SCAN_SHED_DOW == catalog_config.SCAN_SHED_DOW
            and self.SCAN_SHED_DAY == catalog_config.SCAN_SHED_DAY
        ):
            self.update_shedule()
        if catalog_config.SCAN_START_DIRECTLY:
            catalog_config.SCAN_START_DIRECTLY = False
            self.stdout.write(
                "Startup scanning directly by SOPDS_SCAN_START_DIRECTLY flag."
            )
            self.sched.add_job(self.scan, id="scan_directly")

    def start(self):
        writepid(self.pidfile)
        self.SCAN_SHED_DAY = catalog_config.SCAN_SHED_DAY
        self.SCAN_SHED_DOW = catalog_config.SCAN_SHED_DOW
        self.SCAN_SHED_HOUR = catalog_config.SCAN_SHED_HOUR
        self.SCAN_SHED_MIN = catalog_config.SCAN_SHED_MIN
        self.stdout.write(
            "Startup scheduled book-scan (min=%s, hour=%s, day_of_week=%s, day=%s)."
            % (
                self.SCAN_SHED_MIN,
                self.SCAN_SHED_HOUR,
                self.SCAN_SHED_DOW,
                self.SCAN_SHED_DAY,
            )
        )
        self.sched = BlockingScheduler()
        self.sched.add_job(
            self.scan,
            "cron",
            day=self.SCAN_SHED_DAY,
            day_of_week=self.SCAN_SHED_DOW,
            hour=self.SCAN_SHED_HOUR,
            minute=self.SCAN_SHED_MIN,
            id="scan",
        )
        self.sched.add_job(self.check_settings, "cron", minute="*/10", id="check")
        quit_command = "CTRL-BREAK" if sys.platform == "win32" else "CONTROL-C"
        self.stdout.write("Quit the server with %s.\n" % quit_command)
        try:
            self.sched.start()
        except (KeyboardInterrupt, SystemExit):
            pass

    def stop(self, pid):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError as e:
            self.stdout.write("Error stopping sopds_scanner: %s" % str(e))

    def restart(self, pid):
        self.stop(pid)
        self.start()


def writepid(pid_file):
    """
    Write the process ID to disk.
    """
    fp = open(pid_file, "w")
    fp.write(str(os.getpid()))
    fp.close()


def daemonize():
    """
    Detach from the terminal and continue as a daemon.
    """
    # swiped from twisted/scripts/twistd.py
    # See http://www.erlenstar.demon.co.uk/unix/faq_toc.html#TOC16
    if os.fork():  # launch child and...
        os._exit(0)  # kill off parent
    os.setsid()
    if os.fork():  # launch child and...
        os._exit(0)  # kill off parent again.
    os.umask(0)

    std_in = open("/dev/null", "r")
    std_out = open(catalog_config.SCANNER_LOG_FILE, "a+")
    os.dup2(std_in.fileno(), sys.stdin.fileno())
    os.dup2(std_out.fileno(), sys.stdout.fileno())
    os.dup2(std_out.fileno(), sys.stderr.fileno())

    #    null = os.open("/dev/null", os.O_RDWR)
    #    for i in range(3):
    #        try:
    #            os.dup2(null, i)
    #        except OSError as e:
    #            if e.errno != errno.EBADF:
    #                raise
    os.close(std_in.fileno())
    os.close(std_out.fileno())
