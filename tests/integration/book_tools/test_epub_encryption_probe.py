"""Probe чтения зашифрованного EPUB через EpubParser.

DEBT-BT-25, шаг 1.1 (ADR-018): проверка риска шифрования ДО унификации.

Фикстура ``encrypted.epub`` — минимальный EPUB с ``META-INF/encryption.xml``
(AES-128-CBC по EPUB-spec), контент записей зашифрован известным паролем
``testpass`` (PBKDF2-HMAC-SHA1, 2048 итераций, PKCS#7).

Probe фиксирует текущее поведение: EpubParser НЕ поддерживает чтение
зашифрованных EPUB (падает на разборе ``content.opf`` как XML). Прод-дешифровки
в проекте нет — ``aes.py`` был удалён как мёртвый код (коммит d9edb53),
legacy-детектор шифрования удалён вместе с legacy-ветвью EPub
(DEBT-BT-25, шаг 1.4).
"""

import zipfile
from io import BytesIO

import pytest
from lxml import etree

from book_tools.exceptions import EpubStructureException
from book_tools.format.parsers import EpubParser
from book_tools.services import parse_epub


def _encrypted_bytes(path: str) -> BytesIO:
    """Читает фикстуру зашифрованного EPUB из файловой системы."""
    with open(path, "rb") as f:
        return BytesIO(f.read())


def test_fixture_is_encrypted_epub(encrypted_epub) -> None:
    """Фикстура действительно содержит META-INF/encryption.xml и шифрует контент."""
    with zipfile.ZipFile(encrypted_epub) as zf:
        names = zf.namelist()
        assert "META-INF/encryption.xml" in names
        encryption = zf.read("META-INF/encryption.xml")
        assert b"aes128-cbc" in encryption
        # Контент opf зашифрован: не является валидным XML
        opf = zf.read("content.opf")
        with pytest.raises(etree.XMLSyntaxError):
            etree.fromstring(opf)


def test_eparser_does_not_read_encrypted_epub(encrypted_epub) -> None:
    """EpubParser НЕ читает зашифрованный EPUB (probe DEBT-BT-25, шаг 1.1).

    Текущее поведение: ``parse()`` падает с XMLSyntaxError на разборе
    зашифрованного ``content.opf``. Поддержка шифрования отсутствует.
    """
    parser = EpubParser(_encrypted_bytes(encrypted_epub))
    with pytest.raises(etree.XMLSyntaxError):
        parser.parse()


def test_parse_epub_does_not_read_encrypted_epub(encrypted_epub) -> None:
    """Прод-путь parse_epub НЕ читает зашифрованный EPUB (probe DEBT-BT-25).

    Текущее поведение: EpubStructureException (обёртка StructureException).
    """
    with pytest.raises(EpubStructureException):
        parse_epub(_encrypted_bytes(encrypted_epub), "encrypted.epub")
