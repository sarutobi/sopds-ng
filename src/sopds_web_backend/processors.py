from random import randint

from django.db.models import Min, Max

from opds_catalog import settings
from opds_catalog.config import catalog_config
from opds_catalog.models import Book, Counter, bookshelf, lang_menu


def sopds_processor(request):
    args = {}
    args["app_title"] = settings.TITLE
    args["sopds_auth"] = catalog_config.AUTH_ENABLED
    args["sopds_version"] = settings.VERSION
    args["alphabet"] = catalog_config.ALPHABET_MENU_ENABLED
    args["splititems"] = catalog_config.SPLIT_ITEMS_THRESHOLD
    args["fb2tomobi"] = catalog_config.FB2_TO_MOBI_PATH != ""
    args["fb2toepub"] = catalog_config.FB2_TO_EPUB_PATH != ""
    args["nozip"] = settings.NOZIP_FORMATS
    args["cache_t"] = 0

    # if catalog_config.ALPHABET_MENU_ENABLED:
    if args["alphabet"]:
        args["lang_menu"] = lang_menu

    # if catalog_config.AUTH_ENABLED:
    if args["sopds_auth"]:
        user = request.user
        if user.is_authenticated:
            result = []
            # Оптимизация N+1: используем select_related и prefetch_related
            # В футере выводится только последняя добавленная/прочитанная книга
            # (максимальный readtime). Полная полка — на странице полки
            # (web:searchbooks?searchtype=u).
            shelf_items = (
                bookshelf.objects.filter(user=user)
                .select_related("book")
                .prefetch_related("book__authors")
                .order_by("-readtime")[:1]
            )
            for row in shelf_items:
                book = row.book
                p = {
                    "id": row.id,
                    "readtime": row.readtime,
                    "book_id": book.id,
                    "title": book.title,
                    "authors": [
                        {"id": a.id, "full_name": a.full_name}
                        for a in book.authors.all()
                    ],
                }
                result.append(p)
            args["bookshelf"] = result

    # Формируем статистику по каталогу
    stats_data = list(Counter.obj.all().values())
    stats = {d["name"]: d["value"] for d in stats_data}
    stats["lastscan_date"] = Counter.objects.get_lastscan()
    args["stats"] = stats

    # Поиск случайной книги
    books_count = stats.get("allbooks", 0)
    if books_count:
        try:
            # Эффективный поиск случайной записи без OFFSET:
            # 1. Получаем максимальный ID
            bounds = Book.objects.aggregate(min_id=Min("id"), max_id=Max("id"))
            if bounds["min_id"] and bounds["max_id"]:
                # 2. Генерируем случайный ID в диапазоне [min_id, max_id]
                random_id = randint(bounds["min_id"], bounds["max_id"])
                # 3. Берем первую запись с id >= random_id (O(log N) индексный поиск)
                random_book = (
                    Book.objects.filter(id__gte=random_id)
                    .values("id", "title", "annotation")
                    .first()
                )
        except Exception:
            random_book = None
    else:
        random_book = None

    args["random_book"] = random_book

    return args
