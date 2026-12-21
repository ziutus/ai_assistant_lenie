"""Locate a registry event's cited passage in the document it was taken from.

The quote matches ``Document.text`` (the editor text), NOT ``text_md`` that the reader shows, so the anchor is a
chapter number as ``/ner/:id`` counts them (0 = preamble or a text with no ``##`` heading) plus the character
offset in ``text``. Pure functions; no database.
"""

import re

from library.transcript_chapter_boundaries import _HEADING


def locate_quote(text: str | None, quote: str | None) -> tuple[int | None, int | None]:
    """``(chapter_position, char_offset)`` of ``quote`` in ``text``, or ``(None, None)`` when it is not there.

    An exact match wins; otherwise the quote is matched with any run of whitespace and case ignored, because
    the quote is stored with normalized whitespace while the text keeps its line breaks.
    """
    if not text or not quote or not quote.strip():
        return None, None
    offset = text.find(quote)
    if offset < 0:
        words = quote.split()
        match = re.search(r"\s+".join(re.escape(word) for word in words), text, re.IGNORECASE)
        if match is None:
            return None, None
        offset = match.start()
    position = sum(1 for heading in _HEADING.finditer(text) if heading.start() <= offset)
    return position, offset
