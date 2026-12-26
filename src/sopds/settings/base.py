import os
from collections import OrderedDict
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy as _

# Читаем SOPDS_ROOT из окружения (не из .env — проблема курицы и яйца)
SOPDS_ROOT = os.getenv("SOPDS_ROOT", "/opt/sopds-ng")

# DATA_ROOT — поддиректория данных
# (SECRET_KEY_FILE по умолчанию $DATA_ROOT/secret_key.txt — задаётся в скриптах старта)
DATA_ROOT = os.getenv("DATA_ROOT", os.path.join(SOPDS_ROOT, "data"))

# Инициализация для чтения переменных окружения из файла
# https://django-environ.readthedocs.io/en/latest/quickstart.html
env = environ.FileAwareEnv(DEBUG=(bool, False))

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

environ.Env.read_env(os.path.join(DATA_ROOT, ".env"))

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/5.1/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = env("SECRET_KEY")

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = env("DEBUG")

# HTTPS configuration (for self-hosted support)
SOPDS_USE_HTTPS = env.bool("SOPDS_USE_HTTPS", default=False)

# Project version
VERSION = env("SOPDS_VERSION")

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[".localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# SERVER_LOG_LEVEL
SOPDS_SERVER_LOG_LEVEL = env("SOPDS_SERVER_LOG_LEVEL", default="WARNING")

# Application definition

INSTALLED_APPS = [
    "whitenoise.runserver_nostatic",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "constance.backends.database",
    "constance",
    "opds_catalog",
    "sopds_telebot",
    "sopds_web_backend",
    "django.contrib.admin",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "django.middleware.cache.UpdateCacheMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "opds_catalog.middleware.SOPDSLocaleMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "sopds.urls.base"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "sopds_web_backend.processors.sopds_processor",
            ],
        },
    },
]

WSGI_APPLICATION = "sopds.wsgi.application"


# Database
# https://docs.djangoproject.com/en/5.1/ref/settings/#databases
ENGINE = env("SOPDS_DB_ENGINE", default="postgres")

if ENGINE == "postgres":
    default_database = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("SOPDS_DB_NAME"),
        "USER": env("SOPDS_DB_USER"),
        "PASSWORD": env("SOPDS_DB_PASSWORD"),
        "HOST": env("SOPDS_DB_HOST"),
        "PORT": env("SOPDS_DB_PORT"),
    }
elif ENGINE == "mysql":
    default_database = {
        "ENGINE": "django.db.backends.mysql",
        "NAME": env("SOPDS_DB_NAME"),
        "USER": env("SOPDS_DB_USER"),
        "PASSWORD": env("SOPDS_DB_PASSWORD"),
        "HOST": env("SOPDS_DB_HOST"),
        "PORT": env("SOPDS_DB_PORT", default="3306"),
        "OPTIONS": {
            "charset": "utf8mb4",
        },
    }
elif ENGINE == "sqlite":
    default_database = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.path.join(DATA_ROOT, "db.sqlite3"),
        "OPTIONS": {
            "init_command": (
                "PRAGMA journal_mode=WAL;"
                "PRAGMA synchronous=NORMAL;"
                "PRAGMA busy_timeout=5000;"
                "PRAGMA foreign_keys=ON;"
            ),
        },
    }
else:
    raise ImproperlyConfigured(f"Unsupported DB engine: {ENGINE}")

DATABASES = {"default": default_database}

# Memcached
# CACHES = {
#     "default": {
#         "BACKEND": "django.core.cache.backends.memcached.PyMemcacheCache",
#         "LOCATION": "mc:11211",
#     },
#     "redis_cache": {
#         "BACKEND": "django.core.cache.backends.redis.RedisCache",
#         "LOCATION": "redis://redis:6379",
#     },
# }

# Password validation
# https://docs.djangoproject.com/en/5.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        # "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        # "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
# Security settings
# За reverse proxy доверять X-Forwarded-Proto в HTTPS-режиме:
# без этого request.is_secure() = False и CSRF-проверка отклоняет запросы
# с Origin: https://<домен> (Ошибка 403 при логине за прокси)
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if SOPDS_USE_HTTPS else None
)
SECURE_SSL_REDIRECT = SOPDS_USE_HTTPS
SESSION_COOKIE_SECURE = SOPDS_USE_HTTPS
CSRF_COOKIE_SECURE = SOPDS_USE_HTTPS
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# HSTS settings (only if HTTPS is enabled)
SECURE_HSTS_SECONDS = 31536000 if SOPDS_USE_HTTPS else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = SOPDS_USE_HTTPS
SECURE_HSTS_PRELOAD = SOPDS_USE_HTTPS

# Other security headers
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "SAMEORIGIN"
SECURE_REFERRER_POLICY = "same-origin"

# Internationalization
# https://docs.djangoproject.com/en/5.1/topics/i18n/

LOCALE_PATH = os.path.join(BASE_DIR, "sopds/locale")

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True
USE_L10N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.1/howto/static-files/

STATIC_URL = "/static/"
STATIC_ROOT = os.path.join(DATA_ROOT, "static")

# Default primary key field type
# https://docs.djangoproject.com/en/5.1/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CONSTANCE_BACKEND = "constance.backends.database.DatabaseBackend"
# CONSTANCE_DATABASE_CACHE_BACKEND = "default"

CONSTANCE_ADDITIONAL_FIELDS = {
    "language_select": [
        "django.forms.fields.ChoiceField",
        {
            "widget": "django.forms.Select",
            "choices": (("ru-RU", "Russian"), ("en-US", "English")),
        },
    ],
}

LANGUAGE_NAMES = {
    "AZ": _("Azerbaijani"),
    "SQ": _("Albanian"),
    "EN-US": _("American English"),
    "EN": _("English"),
    "HYE": _("Armenian"),
    "HY": _("Armenian"),
    "BA": _("Bashkir"),
    "BE": _("Belorussian"),
    "BG": _("Bulgarian"),
    "HU": _("Hungarian"),
    "VI": _("Vietnamese"),
    "EL": _("Greek"),
    "KA": _("Georgian"),
    "DA": _("Danishs"),
    "HE": _("Hebrew"),
    "IO": _("Ido"),
    "ID": _("Indonesian"),
    "GA": _("Irish"),
    "IS": _("Icelandic"),
    "ES": _("Spanish"),
    "IT": _("Italian"),
    "KK": _("Kazakh"),
    "CA": _("Katalan"),
    "ZH": _("Chinese"),
    "KO": _("Korean"),
    "LV": _("Latvian"),
    "LA": _("Latin"),
    "LT": _("Lithuanian"),
    "MK": _("Macedonian"),
    "DE": _("Germanian"),
    "NE": _("Nepali"),
    "NL": _("Dutch"),
    "NO": _("Norwegian"),
    "IE": _("Occidental"),
    "PL": _("Polish"),
    "PT": _("Portuguese"),
    "RO": _("Romainian"),
    "RU": _("Russian"),
    "RU~": _("Russian"),
    "SR": _("Serbian"),
    "SK": _("Slovak"),
    "TG": _("Tajik"),
    "TT": _("Tatar"),
    "TR": _("Turkish"),
    "UZ": _("Uzbek"),
    "UK": _("Ukrainian"),
    "FI": _("Finnish"),
    "FR": _("French"),
    "HR": _("Chroatian"),
    "CU": _("Church slavonic"),
    "CS": _("Czech"),
    "CV": _("Chuvash"),
    "SV": _("Swedish"),
    "EO": _("Espseranto"),
    "ET": _("Estonian"),
    "SAH": _("Yakut"),
    "JA": _("Japanese"),
}

CONSTANCE_CONFIG = OrderedDict(
    [
        ("SOPDS_LANGUAGE", ("en-US", _("Select language"), "language_select")),
        (
            "SOPDS_ROOT_LIB",
            ("/books/", _("Absolute path to books collection directory")),
        ),
        (
            "SOPDS_BOOK_EXTENSIONS",
            (".pdf .djvu .fb2 .epub .mobi", _("List of managed book files extensions")),
        ),
        ("SOPDS_SCAN_START_DIRECTLY", (False, _("Turn once scanning directly"))),
        ("SOPDS_CACHE_TIME", (1200, _("Pages cache time"))),
        ("SOPDS_TELEBOT_API_TOKEN", ("", _("Telegramm API Token"))),
        (
            "SOPDS_TELEBOT_AUTH",
            (
                True,
                _(
                    "Enable telebot authentication. Test presense telegram username in local users database (case insensetive)."
                ),
            ),
        ),
        ("SOPDS_TELEBOT_MAXITEMS", (10, _("Max items on page"))),
        ("SOPDS_AUTH", (True, _("Enable authentication"))),
        ("SOPDS_ALPHABET_MENU", (True, _("Enable alphabet submenu"))),
        ("SOPDS_DOUBLES_HIDE", (True, _("This flag hides found doublicates"))),
        ("SOPDS_COVER_SHOW", (True, _("This flag activate showing cover of books"))),
        ("SOPDS_SPLITITEMS", (300, _("Max subitems count in alphabet menuitem"))),
        ("SOPDS_MAXITEMS", (60, _("Max items on page"))),
        (
            "SOPDS_TITLE_AS_FILENAME",
            (True, _("Create downloaded filename from book title")),
        ),
        (
            "SOPDS_NOCOVER_PATH",
            (
                "/static/images/sopds-ng-nocover.jpg",
                _("URI of image file showing for book without embedded cover"),
            ),
        ),
        (
            "SOPDS_ZIPSCAN",
            (True, _("This flag activate zip files scanning")),
        ),
        (
            "SOPDS_ZIPCODEPAGE",
            ("cp866", _("Set codepage for filenames inside zipfile")),
        ),
        (
            "SOPDS_INPX_ENABLE",
            (
                False,
                _(
                    "Enables read metadata from inpx-file (and stop scanning deeper from ipx-file place)"
                ),
            ),
        ),
        (
            "SOPDS_INPX_SKIP_UNCHANGED",
            (True, _("Skip scanning INPX with unchanged size after previous scan")),
        ),
        (
            "SOPDS_INPX_TEST_ZIP",
            (
                False,
                _(
                    "Test avialability zip files listed in INPX before add in collection"
                ),
            ),
        ),
        (
            "SOPDS_INPX_TEST_FILES",
            (
                False,
                _(
                    "Test avialability book files listed in INPX before add in collection"
                ),
            ),
        ),
        ("SOPDS_DELETE_LOGICAL", (False, _("Logical deleting unavialable files"))),
        (
            "SOPDS_SCAN_TX_BATCH_SIZE",
            (2000, _("Batch size for scanner transaction batches (1000-5000)")),
        ),
        (
            "SOPDS_SCAN_DELETE_CHUNK_SIZE",
            (1000, _("Chunk size for books deletion (books_del_phisical)")),
        ),
        (
            "SOPDS_SCAN_SHED_MIN",
            ("0", _("sheduled minutes for sopds_scanner (cron syntax)")),
        ),
        (
            "SOPDS_SCAN_SHED_HOUR",
            ("0,12", _("sheduled hours for sopds_scanner (cron syntax)")),
        ),
        (
            "SOPDS_SCAN_SHED_DAY",
            ("*", _("sheduled day for sopds_scanner (cron syntax)")),
        ),
        (
            "SOPDS_SCAN_SHED_DOW",
            ("*", _("sheduled day of weeks for sopds_scanner (cron syntax)")),
        ),
        ("SOPDS_FB2TOEPUB", ("", _("Path to FB2-EPUB converter program"))),
        ("SOPDS_FB2TOMOBI", ("", _("Path to FB2-MOBI converter program"))),
        (
            "SOPDS_TEMP_DIR",
            (os.path.join(DATA_ROOT, "tmp"), _("Path to temporary files directory")),
        ),
        (
            "SOPDS_SERVER_LOG",
            (
                os.path.join(DATA_ROOT, "log/sopds_server.log"),
                _("Path to logfile for sopds_server process"),
            ),
        ),
        (
            "SOPDS_SCANNER_LOG",
            (
                os.path.join(DATA_ROOT, "log/sopds_scanner.log"),
                _("Path to logfile for sopds_scanner process"),
            ),
        ),
        (
            "SOPDS_TELEBOT_LOG",
            (
                os.path.join(DATA_ROOT, "log/sopds_telebot.log"),
                _("Path to logfile for sopds_telebot process"),
            ),
        ),
        (
            "SOPDS_SERVER_PID",
            (
                os.path.join(DATA_ROOT, "tmp/sopds_server.pid"),
                _("Path to pidfile for sopds_server process"),
            ),
        ),
        (
            "SOPDS_SCANNER_PID",
            (
                os.path.join(DATA_ROOT, "tmp/sopds_scanner.pid"),
                _("Path to pidfile for sopds_scanner process"),
            ),
        ),
        (
            "SOPDS_TELEBOT_PID",
            (
                os.path.join(DATA_ROOT, "tmp/sopds_telebot.pid"),
                _("Path to pidfile for sopds_telebot process"),
            ),
        ),
    ]
)

CONSTANCE_CONFIG_FIELDSETS = {
    "1. General Options": (
        "SOPDS_LANGUAGE",
        "SOPDS_ROOT_LIB",
        "SOPDS_BOOK_EXTENSIONS",
        "SOPDS_CACHE_TIME",
        "SOPDS_SCAN_START_DIRECTLY",
    ),
    "2. Server Options": (
        "SOPDS_AUTH",
        "SOPDS_ALPHABET_MENU",
        "SOPDS_DOUBLES_HIDE",
        "SOPDS_COVER_SHOW",
        "SOPDS_SPLITITEMS",
        "SOPDS_MAXITEMS",
        "SOPDS_TITLE_AS_FILENAME",
        "SOPDS_NOCOVER_PATH",
    ),
    "3. Scanner Options": (
        "SOPDS_ZIPSCAN",
        "SOPDS_ZIPCODEPAGE",
        "SOPDS_INPX_ENABLE",
        "SOPDS_INPX_SKIP_UNCHANGED",
        "SOPDS_INPX_TEST_ZIP",
        "SOPDS_INPX_TEST_FILES",
        "SOPDS_DELETE_LOGICAL",
        "SOPDS_SCAN_TX_BATCH_SIZE",
        "SOPDS_SCAN_DELETE_CHUNK_SIZE",
    ),
    "4. Scanner Shedule": (
        "SOPDS_SCAN_SHED_MIN",
        "SOPDS_SCAN_SHED_HOUR",
        "SOPDS_SCAN_SHED_DAY",
        "SOPDS_SCAN_SHED_DOW",
    ),
    "5. Telegramm Bot Options": (
        "SOPDS_TELEBOT_API_TOKEN",
        "SOPDS_TELEBOT_AUTH",
        "SOPDS_TELEBOT_MAXITEMS",
    ),
    "6. Converters Options": ("SOPDS_FB2TOEPUB", "SOPDS_FB2TOMOBI", "SOPDS_TEMP_DIR"),
    "7. Log & PID Files": (
        "SOPDS_SERVER_LOG",
        "SOPDS_SCANNER_LOG",
        "SOPDS_TELEBOT_LOG",
        "SOPDS_SERVER_PID",
        "SOPDS_SCANNER_PID",
        "SOPDS_TELEBOT_PID",
    ),
}

# Logger settings
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{asctime} [P:{process:d}:{thread:d}] {levelname} [{name}:{funcName}:{lineno}]  {message}",
            "style": "{",
        },
        "simple": {
            "format": "{levelname} [{name}:{funcName}:{lineno}] {message}",
            "style": "{",
        },
    },
    "filters": {
        "require_debug_true": {
            "()": "django.utils.log.RequireDebugTrue",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
        "file": {
            "formatter": "verbose",
            "class": "logging.handlers.TimedRotatingFileHandler",
            "when": "midnight",
            "interval": 1,
            "backupCount": 7,
            "filename": os.path.join(DATA_ROOT, "log/sopds-ng.log"),
        },
        "scanner": {
            "formatter": "verbose",
            "class": "logging.FileHandler",
            "filename": os.path.join(DATA_ROOT, "log/sopds-scaner.log"),
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console", "file"],
            "level": "INFO",
            "filters": ["require_debug_true"],
            "propagate": True,
        },
        "opds_catalog": {
            "handlers": ["console", "file"],
            "level": SOPDS_SERVER_LOG_LEVEL,
            "propagate": False,
        },
        "book_tools": {
            "handlers": ["console", "file"],
            "level": SOPDS_SERVER_LOG_LEVEL,
            "propagate": False,
        },
        "scanner": {
            "handlers": ["scanner"],
            "level": SOPDS_SERVER_LOG_LEVEL,
            "propagate": False,
        },
    },
}
