"""Characterization тест эквивалентности обложек: EPub.extract_cover_memory vs EpubParser.extract_cover.

DEBT-BT-25, шаг 1.2 (ADR-018): проверка ДО переключения parse_epub на EpubParser.

Фикстуры: mirer.epub (tests/data) — единственный реальный EPUB в test_rootlib.
Обе реализации извлекают обложку через meta[@name="cover"] → item[@id] → href.
"""

import os

import pytest

from book_tools.format.epub import EPub
from book_tools.format.parsers import EpubParser
from tests.helpers import read_file_as_iobytes


@pytest.fixture(scope="module")
def epub_file(test_rootlib):
    """BytesIO с mirer.epub из test_rootlib."""
    return read_file_as_iobytes(os.path.join(test_rootlib, "mirer.epub"))


def test_cover_equivalence(epub_file):
    """EPub.extract_cover_memory() и EpubParser.extract_cover() возвращают одинаковые байты.

    Проверяется на mirer.epub — EPUB с обложкой черезopf:meta[@name="cover"]
    → item[@id="MIRERUmenjadevjatzhiznejj.jpg"] → images/MIRERUmenjadevjatzhiznejj.jpg.

    Legacy путь: EPubCoverFinder → cover_fileinfos → extract_cover_memory()
    Новый путь: EpubParser.extract_cover() → direct zip read

    Ожидание: обе возвращают bytes длиной 41886 (identical JPEG).
    """
    # Legacy: EPub.extract_cover_memory()
    epub_file.seek(0)
    legacy_epub = EPub(epub_file, "mirer.epub")
    legacy_cover = legacy_epub.extract_cover_memory()
    legacy_epub.close()

    # Новый: EpubParser.extract_cover()
    epub_file.seek(0)
    parser = EpubParser(epub_file)
    parser.parse()
    new_cover = parser.extract_cover()

    # Проверяем что обе не None (обложка найдена)
    assert legacy_cover is not None, (
        "EPub.extract_cover_memory() вернул None — обложка не найдена"
    )
    assert new_cover is not None, (
        "EpubParser.extract_cover() вернул None — обложка не найдена"
    )

    # Проверяем эквивалентность байтов
    assert legacy_cover == new_cover, (
        f"Обложки не эквивалентны: legacy={len(legacy_cover)} bytes, new={len(new_cover)} bytes"
    )

    # Фиксируем ожидаемый размер (characterization)
    assert len(new_cover) == 41886, (
        f"Размер обложки изменился: ожидалось 41886, получено {len(new_cover)}"
    )


def test_cover_both_none_when_no_cover(test_rootlib):
    """EPUB без обложки — обе реализации возвращают None.

    Создаётся минимальный EPUB без cover metadata.
    """
    import io
    import zipfile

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

    # Legacy путь
    buf.seek(0)
    legacy_epub = EPub(buf, "no_cover.epub")
    legacy_cover = legacy_epub.extract_cover_memory()
    legacy_epub.close()

    # Новый путь
    buf.seek(0)
    parser = EpubParser(buf)
    parser.parse()
    new_cover = parser.extract_cover()

    # Обе должны вернуть None
    assert legacy_cover is None, (
        f"EPub.extract_cover_memory() должен вернуть None, получил {legacy_cover!r}"
    )
    assert new_cover is None, (
        f"EpubParser.extract_cover() должен вернуть None, получил {new_cover!r}"
    )
