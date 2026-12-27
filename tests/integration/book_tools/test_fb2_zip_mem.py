from io import BytesIO

from book_tools.format.mimetype import Mimetype
from book_tools.services import create_bookfile_service


def test_create_bookfile_service_fb2_zip_utf8():
    with open("tests/fixtures/fb2_utf8.zip.bin", "rb") as f:
        data = BytesIO(f.read())

    meta = create_bookfile_service(data, "test_utf8.zip")

    assert meta.title == "UTF8 Book"
    # ADR-019: full_name = «Фамилия Имя» (было: «Имя Фамилия»)
    assert any(a.full_name == "Ivanov Ivan" for a in meta.authors)


def test_create_bookfile_service_fb2_zip_cp1251():
    with open("tests/fixtures/fb2_cp1251.zip.bin", "rb") as f:
        data = BytesIO(f.read())

    meta = create_bookfile_service(data, "test_cp1251.zip")

    assert meta.title == "CP1251 Book"
    # ADR-019: full_name = «Фамилия Имя» (было: «Имя Фамилия»)
    assert any(a.full_name == "Петров Петр" for a in meta.authors)
