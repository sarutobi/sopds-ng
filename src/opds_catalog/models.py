from django.contrib.auth.models import User
from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _lazy

counter_allbooks = "allbooks"
counter_allcatalogs = "allcatalogs"
counter_allauthors = "allauthors"
counter_allgenres = "allgenres"
counter_allseries = "allseries"

SIZE_BOOK_FILENAME = 512
SIZE_BOOK_PATH = 512
SIZE_BOOK_FORMAT = 8
SIZE_BOOK_DOCDATE = 32
SIZE_BOOK_LANG = 16
SIZE_BOOK_TITLE = 512
SIZE_BOOK_ANNOTATION = 10000

SIZE_CAT_CATNAME = 190
SIZE_CAT_PATH = SIZE_BOOK_PATH

SIZE_AUTHOR_NAME = 128

SIZE_GENRE = 32
SIZE_GENRE_SECTION = 64
SIZE_GENRE_SUBSECTION = 100

SIZE_SERIES = 150

SOPDS_LANG_CODE_ALL = 0


class LangCode(models.IntegerChoices):
    """Коды языков для книг, авторов и серий."""

    CYRILLIC = 1, _lazy("Кириллица")
    LATIN = 2, _lazy("Латиница")
    DIGITS = 3, _lazy("Цифры")
    OTHER = 9, _lazy("Другое")


LangCodes = {
    LangCode.CYRILLIC: "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЬЫЪЭЮЯабвгдеёжзийклмнопрстуфхцчшщьыъэюя",
    LangCode.LATIN: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    LangCode.DIGITS: "0123456789",
}

SOPDS_LANG_CODE_CYR = LangCode.CYRILLIC
SOPDS_LANG_CODE_LAT = LangCode.LATIN
SOPDS_LANG_CODE_NUM = LangCode.DIGITS
SOPDS_LANG_CODE_OTHER = LangCode.OTHER

lang_menu = {
    LangCode.CYRILLIC: _lazy("Cyrillic"),
    LangCode.LATIN: _lazy("Latin"),
    LangCode.DIGITS: _lazy("Digits"),
    LangCode.OTHER: _lazy("Other symbols"),
    SOPDS_LANG_CODE_ALL: _lazy("Show all"),
}


class Book(models.Model):
    """Модель книги.

    Основная сущность каталога. Содержит метаданные о книге:
    название, авторы, жанры, формат, путь к файлу и пр.
    """

    filename = models.CharField(max_length=SIZE_BOOK_FILENAME, db_index=True)
    path = models.CharField(max_length=SIZE_BOOK_PATH, db_index=True)
    filesize = models.IntegerField(null=False, default=0)
    format = models.CharField(max_length=SIZE_BOOK_FORMAT)
    catalog = models.ForeignKey("Catalog", db_index=True, on_delete=models.CASCADE)
    cat_type = models.IntegerField(null=False, default=0)
    registerdate = models.DateTimeField(null=False, default=timezone.now)
    docdate = models.CharField(max_length=SIZE_BOOK_DOCDATE, db_index=True)
    # favorite = models.IntegerField(null=False, default=0)
    lang = models.CharField(max_length=SIZE_BOOK_LANG)
    title = models.CharField(max_length=SIZE_BOOK_TITLE, db_index=True)
    search_title = models.CharField(
        max_length=SIZE_BOOK_TITLE, default=None, db_index=True
    )
    annotation = models.CharField(max_length=SIZE_BOOK_ANNOTATION)
    lang_code = models.IntegerField(
        null=False, default=LangCode.OTHER, db_index=True, choices=LangCode.choices
    )
    avail = models.IntegerField(null=False, default=0, db_index=True)
    authors = models.ManyToManyField("Author", through="bauthor")
    genres = models.ManyToManyField("Genre", through="bgenre")
    series = models.ManyToManyField("Series", through="bseries")

    def __str__(self):
        return self.title


class Catalog(models.Model):
    """Модель каталога/директории.

    Представляет директорию на диске, содержащую книги или
    вложенные подкаталоги. Строит иерархическую структуру.
    """

    parent = models.ForeignKey(
        "self", null=True, db_index=True, on_delete=models.CASCADE
    )
    cat_name = models.CharField(max_length=SIZE_CAT_CATNAME, db_index=True)
    path = models.CharField(max_length=SIZE_CAT_PATH, db_index=True)
    cat_type = models.IntegerField(null=False, default=0)
    cat_size = models.BigIntegerField(null=True, default=0)


class Author(models.Model):
    """Модель автора книги.

    Содержит полное имя автора и его поисковый вариант,
    а также код языка для алфавитной сортировки.
    """

    full_name = models.CharField(
        max_length=SIZE_AUTHOR_NAME, default=None, db_index=True
    )
    search_full_name = models.CharField(
        max_length=SIZE_AUTHOR_NAME, default=None, db_index=True
    )
    lang_code = models.IntegerField(
        null=False, default=LangCode.OTHER, db_index=True, choices=LangCode.choices
    )


class bauthor(models.Model):
    """Промежуточная таблица связи Book <-> Author (M2M)."""

    book = models.ForeignKey("Book", db_index=True, on_delete=models.CASCADE)
    author = models.ForeignKey("Author", db_index=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["book", "author"], name="unique_book_author"
            ),
        ]


class Genre(models.Model):
    """Модель жанра книги.

    Содержит код жанра, раздел и подраздел для иерархической
    классификации книг (FB2-жанры).
    """

    genre = models.CharField(max_length=SIZE_GENRE, db_index=True)
    section = models.CharField(max_length=SIZE_GENRE_SECTION, db_index=True)
    subsection = models.CharField(max_length=SIZE_GENRE_SUBSECTION, db_index=True)


class bgenre(models.Model):
    """Промежуточная таблица связи Book <-> Genre (M2M)."""

    book = models.ForeignKey("Book", db_index=True, on_delete=models.CASCADE)
    genre = models.ForeignKey("Genre", db_index=True, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["book", "genre"], name="unique_book_genre"),
        ]


class Series(models.Model):
    """Модель серии книг.

    Объединяет книги в серии/циклы. Содержит название серии,
    поисковый вариант и код языка.
    """

    ser = models.CharField(max_length=SIZE_SERIES, db_index=True)
    search_ser = models.CharField(max_length=SIZE_SERIES, default=None, db_index=True)
    lang_code = models.IntegerField(
        null=False, default=LangCode.OTHER, db_index=True, choices=LangCode.choices
    )


class bseries(models.Model):
    """Промежуточная таблица связи Book <-> Series (M2M).

    Содержит номер книги в серии (ser_no) для упорядочивания.
    """

    book = models.ForeignKey("Book", db_index=True, on_delete=models.CASCADE)
    ser = models.ForeignKey("Series", db_index=True, on_delete=models.CASCADE)
    ser_no = models.IntegerField(null=False, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["book", "ser"], name="unique_book_series"),
        ]


class bookshelf(models.Model):
    """Модель книжной полки (промежуточная таблица Book <-> Catalog).

    Хранит информацию о том, какой пользователь какую книгу
    читал и когда (время последнего чтения).
    """

    user = models.ForeignKey(User, db_index=True, on_delete=models.CASCADE)
    book = models.ForeignKey(Book, db_index=True, on_delete=models.CASCADE)
    readtime = models.DateTimeField(null=False, default=timezone.now, db_index=True)


class CounterManager(models.Manager):
    """Менеджер для модели Counter.

    Предоставляет методы для обновления счётчиков,
    получения их значений и времени последнего сканирования.
    """

    def update(self, counter_name, counter_value):
        self.update_or_create(
            name=counter_name,
            defaults={"value": counter_value, "update_time": timezone.now()},
        )

    def update_known_counters(self):
        self.update(counter_allbooks, Book.objects.all().count())
        self.update(counter_allcatalogs, Catalog.objects.all().count())
        self.update(counter_allauthors, Author.objects.all().count())
        self.update(counter_allgenres, Genre.objects.all().count())
        self.update(counter_allseries, Series.objects.all().count())

    def refresh_books(self):
        """Точечное обновление счётчика книг (дешевле update_known_counters).

        Используется в процессе скана для обновления только books-счётчика
        после каждой записанной пачки. Остальные счётчики (авторы, серии,
        жанры, каталоги) обновляются с троттлингом в вызывающем коде.
        """
        self.update(counter_allbooks, Book.objects.all().count())

    def get_counter(self, counter_name):
        try:
            counter = self.get(name=counter_name).value
        except ObjectDoesNotExist:
            counter = 0

        return counter

    def get_lastscan(self):
        try:
            lastscan = self.get(name="allbooks").update_time
        except ObjectDoesNotExist:
            lastscan = None

        return lastscan


class Counter(models.Model):
    """Модель счётчиков (статистика).

    Хранит именованные счётчики (общее количество книг,
    каталогов, авторов, жанров, серий) и время их обновления.
    """

    name = models.CharField(primary_key=True, null=False, blank=False, max_length=16)
    value = models.IntegerField(null=False, default=0)
    update_time = models.DateTimeField(null=False, default=timezone.now)
    obj = models.Manager()
    objects = CounterManager()
