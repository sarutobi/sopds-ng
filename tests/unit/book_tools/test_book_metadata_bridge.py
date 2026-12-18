"""Юнит-тесты моста совместимости book_metadata_to_bookfile.

Покрывает таблицу design.md §2.6 (REQ-UM-07):
- title → BookFile.title (или original_filename)
- description → meta.annotation → BookFile.description
- authors[i]["name"] → Author.full_name (trim)
- authors[i]["sortkey"] → last_name или эвристика (полное имя → последнее слово)
- __add_tag__ → meta.genres
- series_info → meta.series[0] → {"title", "index"}
- language_code → meta.lang
- docdate → meta.docdate
- Пустой full_name → автор пропускается
"""

from io import BytesIO

from book_tools.dto import Author, BookMetadata, Series
from book_tools.services import book_metadata_to_bookfile


class TestBookMetadataToBookFileBridge:
    """Тесты моста unified DTO → BookFile (таблица §2.6)."""

    def test_title_mapping(self):
        """title → BookFile.title (если непустой)."""
        meta = BookMetadata(title="Test Book Title")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.title == "Test Book Title"

    def test_title_fallback_to_filename(self):
        """Пустой title → BookFile.title = original_filename."""
        meta = BookMetadata(title="")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "fallback.fb2", "fb2")

        assert result.title == "fallback.fb2"

    def test_author_full_name_as_name(self):
        """Author.full_name → authors[i]["name"] (с trim)."""
        author = Author(full_name="  Иванов, Иван  ")
        meta = BookMetadata(authors=[author])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert len(result.authors) == 1
        assert result.authors[0]["name"] == "Иванов, Иван"

    def test_author_empty_full_name_skipped(self):
        """Пустой full_name → автор пропускается."""
        author1 = Author(full_name="Иванов, Иван")
        author2 = Author(full_name="")
        author3 = Author(full_name="   ")
        meta = BookMetadata(authors=[author1, author2, author3])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert len(result.authors) == 1
        assert result.authors[0]["name"] == "Иванов, Иван"

    def test_sortkey_from_last_name(self):
        """sortkey = last_name (если заполнен)."""
        author = Author(full_name="Иванов, Иван", last_name="Иванов")
        meta = BookMetadata(authors=[author])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        # sortkey в нижнем регистре
        assert result.authors[0]["sortkey"] == "иванов"

    def test_sortkey_heuristic_fallback(self):
        """sortkey = last_name or full_name.split()[-1] (эвристика, DEBT-BT-18)."""
        # Без last_name → используется последнее слово из full_name
        author = Author(full_name="Иванов Иван")
        meta = BookMetadata(authors=[author])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        # Последнее слово "Иван" в нижнем регистре
        assert result.authors[0]["sortkey"] == "иван"

    def test_multiple_authors(self):
        """Несколько авторов → несколько записей в authors."""
        authors = [
            Author(full_name="Иванов, Иван"),
            Author(full_name="Петров, Пётр"),
        ]
        meta = BookMetadata(authors=authors)
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert len(result.authors) == 2
        # BookFile.authors хранит словари {"name", "sortkey"}
        names = {a["name"] for a in result.authors}
        assert names == {"Иванов, Иван", "Петров, Пётр"}

    def test_genres_as_tags(self):
        """meta.genres → BookFile.tags через __add_tag__."""
        meta = BookMetadata(genres=["Фантастика", "Детектив"])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.tags == ["Фантастика", "Детектив"]

    def test_empty_genres_no_tags(self):
        """Пустые genres → пустые tags."""
        meta = BookMetadata(genres=[])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.tags == []

    def test_annotation_as_description(self):
        """meta.annotation → BookFile.description."""
        meta = BookMetadata(annotation="Очень важная аннотация")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.description == "Очень важная аннотация"

    def test_empty_annotation_no_description(self):
        """Пустая annotation → description не устанавливается (останется None)."""
        meta = BookMetadata(annotation="")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        # description в BookFile инициализируется как None
        assert result.description is None

    def test_series_info_mapping(self):
        """meta.series[0] → series_info = {"title", "index"}."""
        series = Series(name="Серия приключений", series_no=5)
        meta = BookMetadata(series=[series])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.series_info is not None
        assert result.series_info is not None
        assert result.series_info["title"] == "Серия приключений"
        assert result.series_info["index"] == "5"

    def test_empty_series_no_series_info(self):
        """Пустая series → series_info не устанавливается."""
        meta = BookMetadata(series=[])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.series_info is None

    def test_series_empty_name_skipped(self):
        """Series с пустым name → series_info не устанавливается."""
        series = Series(name="", series_no=1)
        meta = BookMetadata(series=[series])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.series_info is None

    def test_language_code_mapping(self):
        """meta.lang → BookFile.language_code."""
        meta = BookMetadata(lang="en")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.language_code == "en"

    def test_empty_lang_no_language_code(self):
        """Пустой lang → language_code не устанавливается."""
        meta = BookMetadata(lang="")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.language_code is None

    def test_docdate_mapping(self):
        """meta.docdate → BookFile.docdate через __set_docdate__."""
        meta = BookMetadata(docdate="2023-01-15")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert result.docdate == "2023-01-15"

    def test_empty_docdate_no_set(self):
        """Пустой docdate → docdate не устанавливается (останется "")."""
        meta = BookMetadata(docdate="")
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        # BookFile инициализирует docdate как ""
        assert result.docdate == ""

    def test_mimetype_and_filename_preserved(self):
        """mimetype и original_filename передаются в BookFile."""
        meta = BookMetadata()
        result = book_metadata_to_bookfile(
            meta, BytesIO(b""), "original_name.fb2", "application/fb2+zip"
        )

        assert result.mimetype == "application/fb2+zip"
        assert result.original_filename == "original_name.fb2"

    def test_complete_metadata(self):
        """Полный набор метаданных — все поля маппятся корректно."""
        author = Author(full_name="Иванов, Иван", last_name="Иванов")
        series = Series(name="Приключения", series_no=3)
        meta = BookMetadata(
            title="Тестовая книга",
            authors=[author],
            genres=["Фантастика", "Приключения"],
            series=[series],
            annotation="Краткое описание книги",
            docdate="2023-06-15",
            lang="ru",
        )

        result = book_metadata_to_bookfile(meta, BytesIO(b""), "book.fb2", "fb2")

        assert result.title == "Тестовая книга"
        assert len(result.authors) == 1
        assert result.authors[0]["name"] == "Иванов, Иван"
        assert result.authors[0]["sortkey"] == "иванов"
        assert result.tags == ["Фантастика", "Приключения"]
        assert result.series_info is not None
        assert result.series_info["title"] == "Приключения"
        assert result.series_info["index"] == "3"
        assert result.description == "Краткое описание книги"
        assert result.language_code == "ru"
        assert result.docdate == "2023-06-15"

    def test_initials_only_author(self):
        """Автор с только initials (FB2 R-16 кейс) → корректный мост."""
        author = Author(full_name="И.О.", initials="И.О.")
        meta = BookMetadata(authors=[author])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert len(result.authors) == 1
        assert result.authors[0]["name"] == "И.О."
        # sortkey: last_name пустой → эвристика → последнее слово = "И.О."
        assert result.authors[0]["sortkey"] == "и.о."

    def test_middle_name_in_full_name(self):
        """Author с отчеством → full_name включает middle_name."""
        author = Author(
            full_name="Иван Иванович Петров",
            first_name="Иван",
            middle_name="Иванович",
            last_name="Петров",
        )
        meta = BookMetadata(authors=[author])
        result = book_metadata_to_bookfile(meta, BytesIO(b""), "file.fb2", "fb2")

        assert len(result.authors) == 1
        assert result.authors[0]["name"] == "Иван Иванович Петров"
        # sortkey = last_name = "Петров"
        assert result.authors[0]["sortkey"] == "петров"

    def test_bookfile_file_stream_passed(self):
        """File stream передаётся в BookFile без изменений."""
        file_stream = BytesIO(b"test content")
        meta = BookMetadata()
        result = book_metadata_to_bookfile(
            meta, file_stream, "file.fb2", "application/fb2+zip"
        )

        assert result.file is file_stream
        assert result.file.read() == b"test content"
