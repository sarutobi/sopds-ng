"""Юнит-тесты parse_author_name и динамической генерации full_name (ADR-019, REQ-UM-08).

Покрывает:
- таблица parse_author_name: split по ВСЕМ запятым, пустые части сохраняют позицию;
- генерация full_name: структура → «Фамилия Имя Отчество», только initials,
  raw-only, ничего нет;
- каждая часть full_name очищается от запятых, повторные пробелы сворачиваются.
"""

import pytest

from book_tools.dto import Author, parse_author_name


class TestParseAuthorName:
    """Таблица parse_author_name (ADR-019, design §2.1)."""

    def test_two_parts_last_first(self):
        """«Фамилия,Имя» → last_name=Фамилия, first_name=Имя."""
        author = parse_author_name("Иванов,Иван")

        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == ""
        assert author.raw == ""

    def test_three_parts_last_first_middle(self):
        """«Фамилия,Имя,Отчество» → last/first/middle."""
        author = parse_author_name("Иванов,Иван,Иванович")

        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович"

    def test_four_parts_middle_joined(self):
        """«Фамилия,Имя,Отчество,фон» → middle="Отчество фон" (остаток через пробел)."""
        author = parse_author_name("Иванов,Иван,Иванович,фон")

        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.middle_name == "Иванович фон"

    def test_empty_middle_part_preserves_position(self):
        """«Белан,,Сергеевич» → last=Белан, first="", middle=Сергеевич."""
        author = parse_author_name("Белан,,Сергеевич")

        assert author.last_name == "Белан"
        assert author.first_name == ""
        assert author.middle_name == "Сергеевич"

    def test_trailing_comma_empty_middle(self):
        """«Белан,Ольга,» → last=Белан, first=Ольга, middle=""."""
        author = parse_author_name("Белан,Ольга,")

        assert author.last_name == "Белан"
        assert author.first_name == "Ольга"
        assert author.middle_name == ""

    def test_no_comma_raw_only(self):
        """Без запятых → raw-only: raw=строка, структурные поля пусты."""
        author = parse_author_name("Иванов Иван")

        assert author.raw == "Иванов Иван"
        assert author.last_name == ""
        assert author.first_name == ""
        assert author.middle_name == ""
        assert author.full_name == "Иванов Иван"

    def test_no_comma_single_word(self):
        """Одно слово без запятых → raw-only."""
        author = parse_author_name("Пушкин")

        assert author.raw == "Пушкин"
        assert author.full_name == "Пушкин"

    def test_empty_string_returns_empty_author(self):
        """Пустая строка → пустой Author (все поля пусты)."""
        author = parse_author_name("")

        assert author.full_name == ""
        assert author.raw == ""
        assert author.last_name == ""
        assert author.first_name == ""
        assert author.middle_name == ""
        assert author.initials == ""

    def test_whitespace_only_returns_empty_author(self):
        """Строка из пробелов → пустой Author."""
        author = parse_author_name("   ")

        assert author.full_name == ""
        assert author.raw == ""

    def test_trim_parts(self):
        """Пробелы вокруг частей обрезаются (trim)."""
        author = parse_author_name("  Иванов ,  Иван  ")

        assert author.last_name == "Иванов"
        assert author.first_name == "Иван"
        assert author.raw == ""

    def test_trim_raw_only(self):
        """Raw-only строка обрезается по краям."""
        author = parse_author_name("  Пушкин  ")

        assert author.raw == "Пушкин"
        assert author.full_name == "Пушкин"


class TestAuthorFullNameGeneration:
    """Генерация full_name (ADR-019, D-UM-8)."""

    def test_structure_last_first_middle(self):
        """Структура → «Фамилия Имя Отчество» (склейка непустых частей)."""
        author = Author(
            last_name="Иванов",
            first_name="Иван",
            middle_name="Иванович",
        )

        assert author.full_name == "Иванов Иван Иванович"

    def test_structure_no_middle(self):
        """Структура без отчества → «Фамилия Имя»."""
        author = Author(
            last_name="Иванов",
            first_name="Иван",
        )

        assert author.full_name == "Иванов Иван"

    def test_structure_only_last(self):
        """Только фамилия → «Фамилия»."""
        author = Author(last_name="Иванов")

        assert author.full_name == "Иванов"

    def test_structure_no_last(self):
        """Имя без фамилии → «Имя»."""
        author = Author(first_name="Иван")

        assert author.full_name == "Иван"

    def test_commas_in_parts_cleaned(self):
        """Запятые внутри частей удаляются: last=«Иванов, Иван» → full_name без запятых."""
        author = Author(
            last_name="Иванов, Иван",
        )

        # Запятая в last_name → заменена на пробел → "Иванов Иван"
        assert author.full_name == "Иванов Иван"
        assert "," not in author.full_name

    def test_repeated_spaces_collapsed(self):
        """Повторные пробелы в частях сворачиваются."""
        author = Author(
            last_name="Иванов  Петров",
            first_name="Иван   Сергеевич",
        )

        assert author.full_name == "Иванов Петров Иван Сергеевич"

    def test_initials_only(self):
        """Только initials → full_name = initials."""
        author = Author(initials="И.О.")

        assert author.full_name == "И.О."

    def test_initials_with_structure_ignored(self):
        """Структура присутствует → initials игнорируются (priority: структура)."""
        author = Author(
            last_name="Иванов",
            first_name="Иван",
            initials="И.О.",
        )

        assert author.full_name == "Иванов Иван"

    def test_raw_only(self):
        """Нет структуры и initials → full_name = raw."""
        author = Author(raw="Александр Мирер")

        assert author.full_name == "Александр Мирер"

    def test_raw_with_commas_preserved(self):
        """Raw-only сохраняет исходную строку (включая запятые)."""
        author = Author(raw="Иванов, Иван")

        assert author.full_name == "Иванов, Иван"

    def test_empty_author(self):
        """Пустой Author → full_name = ""."""
        author = Author()

        assert author.full_name == ""

    def test_structure_with_empty_parts_skipped(self):
        """Пустые части структуры не участвуют в склейке."""
        author = Author(
            last_name="Иванов",
            first_name="",
            middle_name="",
        )

        assert author.full_name == "Иванов"


class TestParseAuthorNameWithInitials:
    """parse_author_name не заполняет initials (только структура или raw)."""

    def test_no_initials_field(self):
        """parse_author_name не использует поле initials."""
        author = parse_author_name("И.О. Иванов")

        assert author.initials == ""
        assert author.raw == "И.О. Иванов"
