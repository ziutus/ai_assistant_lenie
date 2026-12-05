"""Progress of the text analysis of one document, shown as the stage bar on ``/youtube/:id``.

Every stage is derived from data the stage itself leaves behind (headings, rows, LLM usage log). Some work leaves no
trace (moving sentences between chapters) or may legitimately find nothing (events, periods), so the reader can also
mark any stage as done; the mark is stored in ``documents.analysis_progress_marks`` (``{stage: ISO time}``).
"""

import re
from datetime import datetime

from sqlalchemy import select

from library.db.models import (
    CountryDetectionRun, Document, DocumentEvent, DocumentTimePeriod, DocumentTone, LlmUsageLog,
)
from library.transcript_chapter_boundaries import describe_sections, parse_sections

STAGES = (
    ("chapter_list", "Lista rozdziałów"),
    ("formatting", "Formatowanie transkrypcji"),
    ("chapter_review", "Poprawienie rozdziałów"),
    ("countries", "Państwa"),
    ("ner", "NER"),
    ("time_periods", "Okresy historyczne"),
    ("events", "Wydarzenia"),
    ("tones", "Ton rozdziału"),
)
STAGE_KEYS = tuple(key for key, _ in STAGES)

# Per-chapter analyses: result table and the LLM operation that proves a run which found nothing.
_CHAPTER_STAGES = {
    "time_periods": (DocumentTimePeriod, "time_period_classification"),
    "events": (DocumentEvent, "timeline_event_extraction"),
    "tones": (DocumentTone, "tone_classification"),
}


def _chapter_list_state(doc: Document, text: str) -> tuple[str, str]:
    headings = sum(1 for section in parse_sections(text) if section.heading)
    if headings:
        return "done", f"rozdziałów w tekście: {headings}"
    listed = sum(1 for line in (doc.chapter_list or "").splitlines() if line.strip())
    if listed:
        return "partial", f"lista rozdziałów ma {listed} pozycji, ale w transkrypcji nie ma nagłówków"
    return "todo", "brak rozdziałów"


def _formatting_state(text: str) -> tuple[str, str]:
    # Same rule as the "Formatowanie transkrypcji" section: an imported chapter is one heading and one body block,
    # paragraphization adds more body blocks.
    blocks = [block.strip() for block in re.split(r"\n{2,}", text) if block.strip()]
    headings = sum(1 for block in blocks if re.match(r"#{1,2} ", block))
    paragraphs = len(blocks) - headings
    if headings and paragraphs > headings:
        return "done", f"akapitów: {paragraphs}"
    return "todo", "tekst nie jest podzielony na akapity"


def _countries_state(session, doc: Document) -> tuple[str, str]:
    countries = [tag for tag in (doc.tags or "").split(",") if tag.strip().startswith("kraj-")]
    if countries:
        return "done", f"państw w tagach: {len(countries)}"
    detected = session.scalar(
        select(CountryDetectionRun.id).where(CountryDetectionRun.document_id == doc.id).limit(1)
    )
    if detected is not None:
        return "done", "sprawdzone, brak państw"
    return "todo", "nie wykrywano"


def _ner_state(doc: Document) -> tuple[str, str]:
    if doc.entities_checked_at is not None:
        return "done", f"sprawdzone {doc.entities_checked_at.date().isoformat()}"
    if doc.ner_unavailable_at is not None:
        return "todo", "usługa NER była niedostępna"
    return "todo", "nie sprawdzono"


def _chapter_stage_state(session, doc_id: int, stage: str, content: set[int]) -> tuple[str, str]:
    model, operation = _CHAPTER_STAGES[stage]
    positions = set(session.scalars(select(model.chapter_position).where(model.document_id == doc_id).distinct()))
    if positions and not content:
        return "done", "są wyniki dla całego tekstu"
    covered = len(positions & content)
    if content and covered == len(content):
        return "done", f"wyniki w {covered} z {len(content)} rozdziałów"
    if positions:
        return "partial", f"wyniki w {covered} z {len(content)} rozdziałów"
    ran = session.scalar(
        select(LlmUsageLog.id).where(LlmUsageLog.document_id == doc_id, LlmUsageLog.operation == operation).limit(1)
    )
    if ran is not None:
        return "partial", "uruchomione, brak zapisanych wyników"
    return "todo", "nie uruchomiono"


def analysis_progress(session, doc: Document) -> list[dict]:
    """The stages in order: ``{key, label, state: done|partial|todo, detail, marked_at}``."""
    text = doc.text or ""
    sections = describe_sections(text, stored_types=doc.chapter_types) if text.strip() else []
    content = {s["position"] for s in sections if s["type"] == "TEMAT" and not s["is_preamble"]}

    computed = {
        "chapter_list": _chapter_list_state(doc, text),
        "formatting": _formatting_state(text),
        "chapter_review": ("todo", "oznacz ręcznie po sprawdzeniu granic rozdziałów, reklam i szumu"),
        "countries": _countries_state(session, doc),
        "ner": _ner_state(doc),
        **{stage: _chapter_stage_state(session, doc.id, stage, content) for stage in _CHAPTER_STAGES},
    }
    marks = doc.analysis_progress_marks or {}
    return [
        {
            "key": key,
            "label": label,
            "state": "done" if key in marks else computed[key][0],
            "detail": computed[key][1],
            "marked_at": marks.get(key),
        }
        for key, label in STAGES
    ]


def set_stage_mark(doc: Document, stage: str, done: bool) -> None:
    """Mark a stage as done by hand, or withdraw the mark. Raises ``ValueError`` for an unknown stage."""
    if stage not in STAGE_KEYS:
        raise ValueError(f"unknown stage: {stage}")
    marks = dict(doc.analysis_progress_marks or {})
    if done:
        marks[stage] = datetime.now().isoformat(timespec="seconds")
    else:
        marks.pop(stage, None)
    doc.analysis_progress_marks = marks or None
