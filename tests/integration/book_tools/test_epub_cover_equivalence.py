"""Characterization тест обложек: EpubParser.extract_cover (EpubParser-ONLY).

DEBT-BT-25, шаг 1.4 (ADR-018): legacy-ветвь EPub (cover finder,
extract_cover_memory) удалена. Тест переведён в characterization
нового пути: обложка извлекается через opf:meta[@name="cover"] → item[@id]
→ href, фиксация формата/байт на mirer.epub.

Фикстура: mirer.epub (tests/data) — единственный реальный EPUB в test_rootlib.
"""

import io
import os
import zipfile

import pytest

from book_tools.format.parsers import EpubParser
from tests.helpers import read_file_as_iobytes


@pytest.fixture(scope="module")
def epub_file(test_rootlib):
    """BytesIO с mirer.epub из test_rootlib."""
    return read_file_as_iobytes(os.path.join(test_rootlib, "mirer.epub"))


def test_cover_extracted_from_mirer(epub_file):
    """EpubParser.extract_cover() на mirer.epub: обложка найдена, 41886 байт.

    mirer.epub — EPUB с обложкой через opf:meta[@name="cover"]
    → item[@id="MIRERUmenjadevjatzhiznejj.jpg"] → images/MIRERUmenjadevjatzhiznejj.jpg.

    Путь: EpubParser.extract_cover() → direct zip read.
    """
    parser = EpubParser(epub_file)
    parser.parse()
    cover = parser.extract_cover()

    assert cover is not None, (
        "EpubParser.extract_cover() вернул None — обложка не найдена"
    )
    # Фиксация формата: JPEG
    assert cover[:3] == b"\xff\xd8\xff", f"Обложка не JPEG: первые байты {cover[:3]!r}"
    # Фиксация размера (characterization)
    assert len(cover) == 41886, (
        f"Размер обложки изменился: ожидалось 41886, получено {len(cover)}"
    )


def test_cover_none_when_no_cover(test_rootlib):
    """EPUB без обложки — EpubParser.extract_cover() возвращает None.

    Создаётся минимальный EPUB без cover metadata.
    """
    # Минимальный EPUB без обложки
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # mimetype (должен быть первым, ZIP_STORED)
        zf.writestr(
            "mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED
        )
        # container.xml
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        )
        # content.opf без cover
        zf.writestr(
            "content.opf",
            """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>No Cover Book</dc:title>
    <dc:language>en</dc:language>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  </manifest>
 <spine toc="ncx"/>
</package>""",
        )
        # toc.ncx
        zf.writestr(
            "toc.ncx",
            """<?xml version="1.0"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/">
  <head><meta name="dtb:uid" content="test"/></head>
  <docTitle><text>No Cover</text></docTitle>
  <navMap/>
</ncx>""",
        )
    buf.seek(0)

    parser = EpubParser(buf)
    parser.parse()
    cover = parser.extract_cover()

    assert cover is None, (
        f"EpubParser.extract_cover() должен вернуть None, получил {cover!r}"
    )
