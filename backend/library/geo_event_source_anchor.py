"""Locate a registry event's cited passage in the document it was taken from.

The quote matches ``Document.text`` (the editor text), NOT ``text_md`` that the reader shows, so the anchor is a
chapter number as ``/ner/:id`` counts them (0 = preamble or a text with no ``##`` heading) plus the character
offset in ``text``. Pure functions; no database.
"""

import re

from library.transcript_chapter_boundaries import _HEADING


# A shorter fragment (a word, a year) inside a sentence says too little to call it the same passage.
MIN_CONTAINED_QUOTE = 20


def same_passage(first: str | None, second: str | None) -> bool:
    """True when two quotes are one passage: equal, or one is a substantial part of the other.

    Whitespace, case and the surrounding quotation marks and end punctuation are ignored.
    """
    shorter, longer = sorted(
        (re.sub(r"\s+", " ", value or "").strip(' „”"\'.!?…').casefold() for value in (first, second)), key=len,
    )
    if not shorter:
        return False
    return shorter == longer or (len(shorter) >= MIN_CONTAINED_QUOTE and shorter in longer)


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


def reader_chapter(text_md: str | None, quote: str | None) -> int | None:
    """Chapter number as ``/read/:id`` counts it (``detect_chapters`` over ``text_md``, 1-based), or None.

    The reader shows ``text_md``, whose chapters are numbered differently from the editor text the anchor is
    stored on (H1 vs H2 level choice, "(wstęp)" counted as chapter 1), so it is looked up in ``text_md`` itself;
    a quote that is not there (a transcript has no ``text_md``) gives None and the caller falls back to the anchor.
    """
    from library.text_functions import detect_chapters

    if not text_md or not quote or not quote.strip():
        return None
    offset = text_md.find(quote)
    if offset < 0:
        match = re.search(r"\s+".join(re.escape(word) for word in quote.split()), text_md, re.IGNORECASE)
        if match is None:
            return None
        offset = match.start()
    for chapter in detect_chapters(text_md):
        if chapter["char_start"] <= offset < chapter["char_end"]:
            return chapter["position"]
    return None


def backfill_anchors(session, *, apply: bool = False, event_id: int | None = None) -> dict:
    """Fill ``chapter_position`` / ``char_offset`` of sources that have none yet.

    Read-only unless ``apply``; never touches a source that is already anchored. Returns counts and the sources
    whose quote was not found in ``documents.text`` (``unmatched``), so a reviewer can look at them.
    """
    from sqlalchemy import select

    from library.db.models import Document, GeoEventSource

    query = select(GeoEventSource).where(GeoEventSource.chapter_position.is_(None))
    if event_id is not None:
        query = query.where(GeoEventSource.event_id == event_id)
    texts: dict[int, str | None] = {}
    result = {"checked": 0, "located": 0, "unmatched": [], "applied": apply}
    for source in session.scalars(query.order_by(GeoEventSource.id)):
        result["checked"] += 1
        if source.document_id not in texts:
            document = session.get(Document, source.document_id)
            texts[source.document_id] = document.text if document else None
        position, offset = locate_quote(texts[source.document_id], source.anchor_quote)
        if position is None:
            result["unmatched"].append({"id": source.id, "event_id": source.event_id, "document_id": source.document_id})
            continue
        result["located"] += 1
        if apply:
            source.chapter_position, source.char_offset = position, offset
    if apply:
        session.commit()
    return result
