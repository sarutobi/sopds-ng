"""Тесты для views.py и processors.py sopds_web_backend."""

from datetime import datetime

import pytest
from constance.test import override_config
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse
from django.utils import timezone

from opds_catalog.models import Book, Counter, Genre, bookshelf


@pytest.fixture
def counter_with_books(db) -> None:
    """Counter с 'allbooks' для работы sopds_processor."""
    Counter.obj.create(
        name="allbooks",
        value=0,
        update_time=timezone.make_aware(datetime(2024, 1, 1)),
    )


# ──────────────────────────────────────────────
# Вспомогательные функции (без БД)
# ──────────────────────────────────────────────


class TestGetBreadcrumbs:
    def test_basic(self) -> None:
        from sopds_web_backend.views import get_breadcrumbs

        result = get_breadcrumbs("m")
        assert result[0] == "Books"

    def test_with_append(self) -> None:
        from sopds_web_backend.views import get_breadcrumbs

        result = get_breadcrumbs("m", append="test")
        assert result[-1] == "test"


class TestExtractInputParameters:
    def test_with_params(self, rf) -> None:
        from sopds_web_backend.views import _extract_input_parameters

        request = rf.get("/?searchtype=a&searchterms=test&searchterms0=extra&page=3")
        request.user = AnonymousUser()
        result = _extract_input_parameters(request)
        assert result["searchtype"] == "a"
        assert result["page_num"] == "3"

    def test_defaults(self, rf) -> None:
        from sopds_web_backend.views import _extract_input_parameters

        request = rf.get("/")
        request.user = AnonymousUser()
        result = _extract_input_parameters(request)
        assert result["searchtype"] == "m"
        assert result["searchterms"] == ""


# ──────────────────────────────────────────────
# hello, LoginView, LogoutView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestHello:
    def test_hello_ok(self, client, counter_with_books) -> None:
        response = client.get(reverse("web:main"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestLoginView:
    def setup_method(self):
        from django.core.cache import cache

        cache.clear()

    def test_get(self, client, counter_with_books) -> None:
        response = client.get(reverse("web:login"))
        assert response.status_code == 200

    def test_post_valid(self, client, django_user, counter_with_books) -> None:
        response = client.post(
            reverse("web:login"), {"username": "test", "password": "secret"}
        )
        assert response.status_code == 302

    def test_post_invalid(self, client, counter_with_books) -> None:
        response = client.post(
            reverse("web:login"), {"username": "test", "password": "wrong"}
        )
        assert response.status_code == 403

    def test_post_inactive(self, client, django_user, counter_with_books) -> None:
        django_user.is_active = False
        django_user.save()
        response = client.post(
            reverse("web:login"), {"username": "test", "password": "secret"}
        )
        assert response.status_code == 403

    def test_rate_limiting(self, client, counter_with_books) -> None:
        # Превышаем лимит (по умолчанию 5)
        for _ in range(5):
            client.post(reverse("web:login"), {"username": "test", "password": "wrong"})

        response = client.post(
            reverse("web:login"), {"username": "test", "password": "wrong"}
        )
        assert response.status_code == 429
        assert "Too many login attempts" in response.content.decode()

    def test_rate_limit_reset(self, client, django_user, counter_with_books) -> None:
        # 3 неудачных попытки
        for _ in range(3):
            client.post(reverse("web:login"), {"username": "test", "password": "wrong"})

        # Успешный вход
        response = client.post(
            reverse("web:login"), {"username": "test", "password": "secret"}
        )
        assert response.status_code == 302

        # Проверяем, что счетчик сброшен (можно сделать еще 3 неудачных попытки без блокировки)
        for _ in range(3):
            response = client.post(
                reverse("web:login"), {"username": "test", "password": "wrong"}
            )
            assert response.status_code == 403

    def test_rate_limit_forwarded_ip(self, client, counter_with_books) -> None:
        # Имитируем запрос через прокси
        for _ in range(5):
            client.post(
                reverse("web:login"),
                {"username": "test", "password": "wrong"},
                HTTP_X_FORWARDED_FOR="1.2.3.4",
            )

        response = client.post(
            reverse("web:login"),
            {"username": "test", "password": "wrong"},
            HTTP_X_FORWARDED_FOR="1.2.3.4",
        )
        assert response.status_code == 429

        # Проверяем, что другой IP не заблокирован
        response = client.post(
            reverse("web:login"),
            {"username": "test", "password": "wrong"},
            HTTP_X_FORWARDED_FOR="5.6.7.8",
        )
        assert response.status_code == 403


@pytest.mark.django_db
class TestLogoutView:
    def test_logout(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:logout"))
        assert response.status_code == 302


# ──────────────────────────────────────────────
# SearchBooksView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestSearchBooksView:
    def _create_book(self, catalog, title="КНИГА") -> Book:
        """Создаёт книгу с указанным search_title."""
        return Book.objects.create(
            filename="test.fb2",
            path=".",
            format="fb2",
            search_title=title,
            catalog=catalog,
        )

    def test_get(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:searchbooks"))
        assert response.status_code == 200


# ──────────────────────────────────────────────
# SearchSeriesView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestSearchSeriesView:
    def test_contains(self, client, django_user, counter_with_books, series) -> None:
        client.force_login(django_user)
        response = client.get(
            reverse("web:searchseries"),
            {"searchtype": "m", "searchterms": "MYWORK"},
        )
        assert response.status_code == 200

    def test_startswith(self, client, django_user, counter_with_books, series) -> None:
        client.force_login(django_user)
        response = client.get(
            reverse("web:searchseries"),
            {"searchtype": "b", "searchterms": "MYWORK"},
        )
        assert response.status_code == 200

    def test_exact(self, client, django_user, counter_with_books, series) -> None:
        client.force_login(django_user)
        response = client.get(
            reverse("web:searchseries"),
            {"searchtype": "e", "searchterms": "MYWORK"},
        )
        assert response.status_code == 200


# ──────────────────────────────────────────────
# SearchAuthorsView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestSearchAuthorsView:
    def test_search(self, client, django_user, counter_with_books, author) -> None:
        client.force_login(django_user)
        response = client.get(
            reverse("web:searchauthors"),
            {"searchtype": "m", "searchterms": "ШЕЛЕПНЕВ"},
        )
        assert response.status_code == 200


# ──────────────────────────────────────────────
# CatalogsView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestCatalogsView:
    def test_root(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:catalog"))
        assert response.status_code == 200

    def test_with_cat(self, client, django_user, counter_with_books, catalog) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:catalog"), {"cat": str(catalog.id)})
        assert response.status_code == 200


# ──────────────────────────────────────────────
# BooksView, AuthorsView, SeriesView, GenresView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestBooksView:
    def test_no_params(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:book"))
        assert response.status_code == 200

    def test_with_lang(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:book"), {"lang": "1"})
        assert response.status_code == 200


@pytest.mark.django_db
class TestAuthorsView:
    def test_no_params(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:author"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestSeriesView:
    def test_no_params(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:series"))
        assert response.status_code == 200


@pytest.mark.django_db
class TestGenresView:
    def test_root(self, client, django_user, counter_with_books) -> None:
        client.force_login(django_user)
        response = client.get(reverse("web:genre"))
        assert response.status_code == 200


# ──────────────────────────────────────────────
# BSDelView + BSClearView
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestBSDelView:
    def test_delete(
        self, client, django_user, counter_with_books, book_with_relations
    ) -> None:
        bookshelf.objects.create(user=django_user, book=book_with_relations)
        client.force_login(django_user)
        response = client.get(
            reverse("web:bsdel"), {"book": str(book_with_relations.id)}
        )
        assert response.status_code == 302


@pytest.mark.django_db
class TestBSClearView:
    def test_clear(
        self, client, django_user, counter_with_books, book_with_relations
    ) -> None:
        bookshelf.objects.create(user=django_user, book=book_with_relations)
        client.force_login(django_user)
        response = client.get(reverse("web:bsclear"))
        assert response.status_code == 302


# ──────────────────────────────────────────────
# sopds_processor
# ──────────────────────────────────────────────


@pytest.mark.django_db
class TestSopdsProcessor:
    def test_basic(self, rf, counter_with_books) -> None:
        from sopds_web_backend.processors import sopds_processor

        request = rf.get("/")
        request.user = AnonymousUser()
        result = sopds_processor(request)
        assert "app_title" in result
        assert "stats" in result

    def test_alphabet_menu(self, rf, counter_with_books) -> None:
        from sopds_web_backend.processors import sopds_processor

        with override_config(SOPDS_ALPHABET_MENU=True):
            request = rf.get("/")
            request.user = AnonymousUser()
            result = sopds_processor(request)
            assert "lang_menu" in result

    def test_bookshelf_contains_only_latest_book(
        self, rf, django_user, counter_with_books, catalog
    ) -> None:
        """Футер показывает только последнюю книгу с максимальным readtime."""
        from sopds_web_backend.processors import sopds_processor

        b1 = Book.objects.create(
            filename="b1.fb2",
            path=".",
            format="fb2",
            title="Старая",
            search_title="СТАРЫЙ",
            catalog=catalog,
        )
        b2 = Book.objects.create(
            filename="b2.fb2",
            path=".",
            format="fb2",
            title="Новая",
            search_title="НОВЫЙ",
            catalog=catalog,
        )

        # Создаём записи на полке с разными readtime
        shelf1 = bookshelf.objects.create(user=django_user, book=b1)
        shelf2 = bookshelf.objects.create(user=django_user, book=b2)

        # Устанавливаем readtime в разное время
        shelf1.readtime = timezone.make_aware(datetime(2024, 1, 1))
        shelf1.save()
        shelf2.readtime = timezone.make_aware(datetime(2024, 12, 31))
        shelf2.save()

        # Аутентифицированный пользователь
        request = rf.get("/")
        request.user = django_user

        result = sopds_processor(request)

        # Проверяем, что в контексте ровно 1 элемент
        assert len(result["bookshelf"]) == 1
        # Проверяем, что это книга с максимальным readtime
        assert result["bookshelf"][0]["book_id"] == b2.id
