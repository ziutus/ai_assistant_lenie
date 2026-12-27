"""Timeline entries a reader marked as wrongly analysed: the queue and the approved fix.

The fix itself is worked out outside the application (the /lenie-event-fix skill), because it may need a code
change in the extractor, not only new values in one row.
"""

import datetime
import json

from sqlalchemy import func, select

from library.db.models import Document, DocumentEvent
from library.geopolitics_service import GeopoliticsError
from library.transcript_chapter_boundaries import parse_sections

MAX_COMMENT_LENGTH = 2000
MAX_ANALYSIS_LENGTH = 30000
CONTEXT_CHARS = 400
PRECISIONS = ("day", "month", "year", "decade", "century", "era", "unknown")


def chapter_of(text: str, position: int | None) -> tuple[str, str]:
    """Title and body of one chapter numbered like ``/ner/:id`` (preamble = 0); empty when there is none."""
    number = 0
    for section in parse_sections(text or ""):
        if section.heading:
            number += 1
        elif not section.body.strip():
            continue
        if number == position:
            return section.heading.lstrip("# ").strip(), section.body
    return "", ""


def quote_context(body: str, quote: str | None) -> str:
    """The quoted passage with some text on both sides; empty when the quote is not in the chapter."""
    folded, needle = " ".join(body.split()), " ".join((quote or "").split())
    start = folded.casefold().find(needle.casefold()) if needle else -1
    if start < 0:
        return ""
    return folded[max(0, start - CONTEXT_CHARS):start + len(needle) + CONTEXT_CHARS]


def request_review(
    session, document_event_id: int, requested: bool, comment: str | None, analysis: dict | None = None,
) -> DocumentEvent:
    """Mark or unmark an entry. ``analysis`` is what the reader saw when marking it from the registry form:
    ``{proposal: the model's suggestion (model, prompt version, answer) or null, form: the corrected values}``."""
    row = _row(session, document_event_id)
    if comment is not None and not isinstance(comment, str):
        raise GeopoliticsError("comment musi być tekstem", 400)
    comment = (comment or "").strip()
    if len(comment) > MAX_COMMENT_LENGTH:
        raise GeopoliticsError(f"Komentarz może mieć najwyżej {MAX_COMMENT_LENGTH} znaków", 400)
    if analysis is not None and not isinstance(analysis, dict):
        raise GeopoliticsError("analysis musi być obiektem", 400)
    if analysis and len(json.dumps(analysis, ensure_ascii=False)) > MAX_ANALYSIS_LENGTH:
        raise GeopoliticsError(f"analysis może mieć najwyżej {MAX_ANALYSIS_LENGTH} znaków", 400)
    row.review_details = (analysis or None) if requested else None
    row.review_requested_at = datetime.datetime.now() if requested else None
    row.review_comment = (comment or None) if requested else None
    session.flush()
    return row


def review_queue(session, limit: int, offset: int) -> tuple[list[dict], int]:
    """Marked entries, oldest request first, each with what is needed to judge it."""
    marked = DocumentEvent.review_requested_at.is_not(None)
    total = session.scalar(select(func.count()).select_from(DocumentEvent).where(marked)) or 0
    rows = session.execute(
        select(DocumentEvent, Document).join(Document, Document.id == DocumentEvent.document_id)
        .where(marked).order_by(DocumentEvent.review_requested_at, DocumentEvent.id)
        .limit(limit).offset(offset)
    ).all()
    items = []
    for event, doc in rows:
        title, body = chapter_of(doc.text or doc.text_md or "", event.chapter_position)
        items.append({
            "id": event.id,
            "document_id": doc.id,
            "document_title": doc.title,
            "document_type": doc.document_type,
            "published_on": doc.published_on.isoformat() if doc.published_on else None,
            "chapter_position": event.chapter_position,
            "chapter_title": title,
            "date_text": event.date_text,
            "event_date": event.event_date.isoformat() if event.event_date else None,
            "event_date_end": event.event_date_end.isoformat() if event.event_date_end else None,
            "date_precision": event.date_precision,
            "description": event.description,
            "anchor_quote": event.anchor_quote,
            "context": quote_context(body, event.anchor_quote),
            "review_comment": event.review_comment,
            "prompt_version": event.prompt_version,
            "analysis": event.review_details,
            "review_requested_at": event.review_requested_at.isoformat(),
        })
    return items, total


def apply_fix(session, document_event_id: int, data: dict) -> DocumentEvent:
    """Write the reviewer-approved values; ``resolved: true`` takes the entry out of the queue."""
    row = _row(session, document_event_id)
    produced = ("date_text", "description", "event_date", "event_date_end", "date_precision", "sort_year")
    previous = tuple(getattr(row, field) for field in produced)
    for field in ("date_text", "description"):
        if field in data:
            value = str(data[field] or "").strip()
            if not value:
                raise GeopoliticsError(f"{field} nie może być puste", 400)
            setattr(row, field, value)
    for field in ("event_date", "event_date_end"):
        if field in data:
            try:
                value = datetime.date.fromisoformat(data[field]) if data[field] else None
            except (TypeError, ValueError):
                raise GeopoliticsError(f"{field} musi mieć format RRRR-MM-DD", 400) from None
            setattr(row, field, value)
    if "date_precision" in data:
        if data["date_precision"] not in PRECISIONS:
            raise GeopoliticsError("date_precision: " + ", ".join(PRECISIONS), 400)
        row.date_precision = data["date_precision"]
    if row.event_date and row.event_date_end and row.event_date_end < row.event_date:
        raise GeopoliticsError("Koniec zakresu nie może być przed początkiem", 400)
    if "event_date" in data:
        row.sort_year = row.event_date.year if row.event_date else None
    if previous != tuple(getattr(row, field) for field in produced):
        row.prompt_version = None
    if data.get("resolved"):
        row.review_requested_at = row.review_comment = row.review_details = None
    session.flush()
    return row


def _row(session, document_event_id: int) -> DocumentEvent:
    row = session.get(DocumentEvent, document_event_id)
    if row is None:
        raise GeopoliticsError("Wpis osi czasu nie istnieje", 404)
    return row
