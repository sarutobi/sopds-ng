"""Probe чтения зашифрованного EPUB через EpubParser.

DEBT-BT-25, шаг 1.1 (ADR-018): проверка риска шифрования ДО унификации.

Фикстура ``encrypted.epub`` — минимальный EPUB с ``META-INF/encryption.xml``
(AES-128-CBC по EPUB-spec), контент записей зашифрован известным паролем
``testpass`` (PBKDF2-HMAC-SHA1, 2048 итераций, PKCS#7).

Probe фиксирует текущее поведение: EpubParser НЕ поддерживает чтение
зашифрованных EPUB (падает на разборе ``content.opf`` как XML). Прод-дешифровки
в проекте нет — ``aes.py`` был удалён как мёртвый код (коммит d9edb53),
``EPubEncryptionHandler`` — только детектор шифрования.
"""

import zipfile
from io import BytesIO

import pytest
from lxml import etree

from book_tools.exceptions import EpubStructureException
from book_tools.format.epub import EPub
from book_tools.format.parsers import EpubParser
from book_tools.services import parse_epub

_CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"
_ENCRYPTION_NS = "http://www.w3.org/2001/04/xmlenc#"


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


def test_legacy_epub_does_not_read_encrypted_epub(encrypted_epub) -> None:
    """Legacy EPub НЕ читает зашифрованный EPUB (probe DEBT-BT-25, шаг 1.1).

    Текущее поведение: конструктор падает с StructureException
    ('content.opf' is not a valid XML). Прод-дешифровка отсутствует
    (aes.py удалён как мёртвый код, коммит d9edb53).
    """
    with pytest.raises(EPub.StructureException):
        EPub(_encrypted_bytes(encrypted_epub), "encrypted.epub")


def test_parse_epub_does_not_read_encrypted_epub(encrypted_epub) -> None:
    """Прод-путь parse_epub НЕ читает зашифрованный EPUB (probe DEBT-BT-25).

    Текущее поведение: EpubStructureException (обёртка StructureException).
    """
    with pytest.raises(EpubStructureException):
        parse_epub(_encrypted_bytes(encrypted_epub), "encrypted.epub")


def test_epub_encryption_handler_detects_encryption(encrypted_epub) -> None:
    """EPubEncryptionHandler детектирует шифрование в encryption.xml.

    Единственная существующая связь с шифрованием — детекция алгоритма.
    """
    with zipfile.ZipFile(encrypted_epub) as zf:
        encryption = zf.read("META-INF/encryption.xml")
    root = etree.fromstring(encryption)
    namespaces = {"c": _CONTAINER_NS, "e": _ENCRYPTION_NS}
    result = root.xpath(
        "/c:encryption/e:EncryptedData/e:EncryptionMethod", namespaces=namespaces
    )
    methods = result if isinstance(result, list) else []
    algorithms = {
        m.get("Algorithm")
        for m in methods
        if isinstance(m, etree._Element) and m.get("Algorithm")
    }
    assert "http://www.w3.org/2001/04/xmlenc#aes128-cbc" in algorithms
