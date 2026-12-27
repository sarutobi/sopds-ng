"""Unit-тесты канона нормализации ``BookWriter._normalize_string``.

Проверяют целевой формат поисковых ключей:
- author: ``"ФАМИЛИЯ ИМЯ"`` (фамилия первой, пробел, без запятой, UPPER);
- series: UPPER, спецсимволы → пробел, без повторов пробелов.

Тесты не требуют БД (нормализация — чистая функция).
"""

from opds_catalog.services.book_writer import BookWriter


def _writer() -> BookWriter:
    """Возвращает инстанс ``BookWriter`` без прогрева (чистая функция)."""
    return BookWriter()


class TestNormalizeAuthor:
    """Нормализация имени автора до канона ``"ФАМИЛИЯ ИМЯ"`` (UPPER)."""

    def test_first_last_reorder(self):
        """«Имя Фам» (без запятой) → фамилия первой, пробел, UPPER."""
        assert _writer()._normalize_string("Иван Иванов", "author") == "ИВАНОВ ИВАН"

    def test_with_comma(self):
        """«Фам, Имя» (с запятой) → без запятой, пробел, UPPER."""
        assert _writer()._normalize_string("Иванов, Иван", "author") == "ИВАНОВ ИВАН"

    def test_multiple_commas(self):
        """«Белавина,Нонна,Сергеевна» → БЕЛАВИНА НОННА СЕРГЕЕВНА (ADR-019)."""
        assert (
            _writer()._normalize_string("Белавина,Нонна,Сергеевна", "author")
            == "БЕЛАВИНА НОННА СЕРГЕЕВНА"
        )

    def test_comma_with_spaces(self):
        """«Иванов , Иван » → ИВАНОВ ИВАН (пробелы вокруг запятой схлопнуты)."""
        assert _writer()._normalize_string("Иванов , Иван ", "author") == "ИВАНОВ ИВАН"

    def test_single_word(self):
        """Одно слово (только фамилия) → UPPER без изменений."""
        assert _writer()._normalize_string("Пушкин", "author") == "ПУШКИН"

    def test_three_words(self):
        """«Имя Отчество Фам» → «Фам Имя Отчество» (фамилия первой, UPPER)."""
        assert (
            _writer()._normalize_string("Александр Сергеевич Пушкин", "author")
            == "ПУШКИН АЛЕКСАНДР СЕРГЕЕВИЧ"
        )

    def test_comma_and_spaces(self):
        """Лишние пробелы вокруг запятой схлопываются в один."""
        assert _writer()._normalize_string("Иванов , Иван", "author") == "ИВАНОВ ИВАН"


class TestNormalizeSeries:
    """Нормализация названия серии до UPPER-ключа (спецсимволы → пробел)."""

    def test_latin_with_punctuation(self):
        """Латиница: спецсимволы → пробел, UPPER."""
        assert _writer()._normalize_string("My Series!", "series") == "MY SERIES"

    def test_cyrillic_collapse_spaces(self):
        """Кириллица: без повторов пробелов, UPPER."""
        assert _writer()._normalize_string("Моя  Серия", "series") == "МОЯ СЕРИЯ"

    def test_mixed_case_preserved_as_upper(self):
        """Регистр входа не важен — ключ всегда UPPER (не теряет заглавные)."""
        assert _writer()._normalize_string("aBc DeF", "series") == "ABC DEF"

    def test_empty(self):
        """Пустая строка → пустой ключ."""
        assert _writer()._normalize_string("", "series") == ""

    def test_only_special_chars(self):
        """Только спецсимволы → пустой ключ."""
        assert _writer()._normalize_string("!!! ???", "series") == ""
