import zipfile
from io import BytesIO

import pytest

from book_tools.format.parsers import EpubParser


def test_epub_broken_zip():
    # Создаем минимальный валидный zip
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")

    data = buf.getvalue()
    # Портим данные в конце файла, чтобы zipfile обнаружил ошибку CRC/структуры
    broken_data = data[:-5] + b"\xff\xff\xff\xff\xff"
    broken_buf = BytesIO(broken_data)

    parser = EpubParser(broken_buf)
    # Повреждённый архив: validate() не проходит, parse() падает с ValueError
    assert parser.validate() is False
    with pytest.raises(ValueError):
        parser.parse()
