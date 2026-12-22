"""Historical periods of the chapters that mention a name, as a hint for choosing whom the text is about.

Reads the stored ``document_time_periods`` rows (stage "Okresy historyczne", run before NER). Without them, or when
the text talks about recent years only, nothing is returned and the callers behave as if this module did not exist.
"""

import logging
import re

from sqlalchemy import select

from library.db.models import DocumentTimePeriod
from library.text_functions import detect_chapters
from library.transcript_chapter_boundaries import parse_sections

logger = logging.getLogger(__name__)

# A period that ended at least this many years before publication is "history": people named there may be long dead.
HISTORICAL_AFTER_YEARS = 10


def chapter_texts(doc) -> dict[int, str]:
    """{chapter_position: text} in the numbering the period rows use.

    Transcripts with ``##`` chapters are numbered like ``/ner/:id`` (preamble = 0); other texts (books, articles)
    like the reader (``detect_chapters``). Empty when the document has no chapters.
    """
    text = getattr(doc, "text", None) or ""
    sections = parse_sections(text) if text.strip() else []
    if any(section.heading for section in sections):
        chapters: dict[int, str] = {}
        number = 0
        for section in sections:
            number += 1 if section.heading else 0
            chapters[number] = f"{section.heading or ''}\n{section.body}"
        return chapters
    text = getattr(doc, "text_md", None) or text
    return {ch["position"]: text[ch["char_start"]:ch["char_end"]] for ch in detect_chapters(text)}


def _mentioned_in(text: str, names: list[str]) -> bool:
    folded = text.casefold()
    return any(re.search(r"(?<!\w)" + re.escape(name.casefold()), folded) for name in names if name.strip())


def _format_year(year: int) -> str:
    return f"{-year} p.n.e." if year < 0 else str(year)


def historical_periods(session, doc, names: list[str]) -> list[str]:
    """Ranges such as ``"1918–1939"`` discussed where ``names`` appear; empty unless some of them are history.

    With history present, a recent period of the same chapters is listed as ``"czasy bieżące"``, so a person of
    today mentioned next to a historical digression is not ruled out. Fails soft: a hint must not break NER.
    """
    try:
        document_id = getattr(doc, "id", None)
        if document_id is None:
            return []
        rows = [
            row for row in session.scalars(
                select(DocumentTimePeriod)
                .where(DocumentTimePeriod.document_id == document_id, DocumentTimePeriod.confidence != "low")
            )
            if row.subject_period_end_year is not None
        ]
        if not rows:
            return []
        chapters = chapter_texts(doc)
        if chapters:
            positions = {position for position, text in chapters.items() if _mentioned_in(text, names)}
            rows = [row for row in rows if row.chapter_position is None or row.chapter_position in positions]
        published = getattr(doc, "published_on", None) or getattr(doc, "ingested_at", None)
        if published is None:
            return []
        limit = published.year - HISTORICAL_AFTER_YEARS
        history = sorted(
            {(row.subject_period_start_year, row.subject_period_end_year) for row in rows
             if row.subject_period_end_year <= limit},
            key=lambda pair: (pair[1], pair[0] or pair[1]),
        )
        if not history:
            return []
        ranges = [
            _format_year(end) if start in (None, end) else f"{_format_year(start)}–{_format_year(end)}"
            for start, end in history
        ]
        if any(row.subject_period_end_year > limit for row in rows):
            ranges.append("czasy bieżące")
        return ranges
    except Exception:
        logger.exception("historical period lookup failed for document %s", getattr(doc, "id", None))
        return []
