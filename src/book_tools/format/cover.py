# -*- coding: utf-8 -*-
"""Извлечение обложек для не-FB2 форматов (диспетч по MIME-типу).

Хелпер вне контракта BookMetadata (D-UM-5): обложка остаётся отдельным
механизмом, DTO не расширяется. Заменяет legacy-вызов
create_bookfile(...).extract_cover_memory() в opds_catalog/dl.py
(DEBT-CAT-49): create_bookfile после ADR-017 возвращает BookMetadata
без метода extract_cover_memory, из-за чего обложки не-FB2 книг
(EPUB, MOBI) молча не отдавались (проглоченный AttributeError).

Диспетч по MIME-типу:
    EPUB -> EpubParser.extract_cover()
    MOBI -> BookMobi.unpackMobiCover()
    FB2  -> FB2.extract_cover() (на случай вызова с FB2-MIME)
    иначе -> None

Модуль Django-free (ограничение book_tools).
"""

import logging
from io import BytesIO
from zipfile import BadZipFile

from book_tools.exceptions import ParserError
from book_tools.format.mimetype import Mimetype
from book_tools.format.parsers import FB2, EpubParser
from book_tools.pymobi.mobi import BookMobi

logger = logging.getLogger(__name__)


def extract_cover_for(data: BytesIO, filename: str, mimetype: str) -> bytes | None:
    """Извлекает обложку книги по MIME-типу.

    Args:
        data: содержимое файла книги.
        filename: имя файла (используется в сообщениях об ошибках).
        mimetype: MIME-тип книги (например, Mimetype.EPUB).

    Returns:
        bytes: байты обложки, либо None, если обложка не найдена
        или формат не поддерживается для извлечения обложек.
    """
    try:
        if mimetype == Mimetype.EPUB:
            parser = EpubParser(data)
            parser.parse()
            return parser.extract_cover()
        if mimetype == Mimetype.MOBI:
            return BookMobi(data).unpackMobiCover()
        if mimetype in (Mimetype.FB2, Mimetype.FB2_ZIP):
            return FB2(data).extract_cover()
        logger.debug("Cover extraction not supported for %s (%s)", filename, mimetype)
        return None
    except (ParserError, BadZipFile, ValueError, AttributeError) as e:
        # Повреждённая/нечитаемая книга — обложка не отдаётся (как и раньше,
        # но без проглатывания не-FB2 регрессии: AttributeError здесь означает
        # только повреждённые данные, а не отсутствие метода у DTO).
        logger.warning("Error while extract cover from %s: %s", filename, e)
        return None
