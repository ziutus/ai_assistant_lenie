"""Progress of the text analysis of one document, shown as the stage bar on ``/youtube/:id``.

Every stage is derived from data the stage itself leaves behind (headings, rows, LLM usage log). Some work leaves no
trace (moving sentences between chapters) or may legitimately find nothing (events, periods), so the reader can also
mark any stage as done; the mark is stored in ``documents.analysis_progress_marks`` (``{stage: ISO time}``). The same
column keeps chapter positions for office detection and the outcomes of each section of a shared analysis.
"""

import re
from datetime import datetime

from sqlalchemy import cast, func, select
from sqlalchemy.dialects.postgresql import JSONB

from library.db.models import (
    CountryDetectionRun, Document, DocumentAnalysisJob, DocumentAnalysisRun, DocumentChunk, DocumentEmbedding,
    DocumentEvent, DocumentOfficeMention, DocumentTimePeriod, DocumentTone, GeoEventSource, LlmUsageLog,
    TranscriptCorrectionApplication, TranscriptSpellcheckMemory,
)
from library.transcript_chapter_boundaries import describe_sections, parse_sections

STAGES = (
    ("metadata", "Metadane"),
    ("cleanup", "Czyszczenie tekstu"),  # articles only
    ("chapter_list", "Lista rozdziałów"),
    # Chapter boundaries are settled first: paragraphs are laid out inside the chapters, so moving sentences between
    # chapters afterwards would invalidate them.
    ("chapter_review", "Poprawienie rozdziałów"),
    ("formatting", "Formatowanie transkrypcji"),
    ("spellcheck", "Błędy transkrypcji"),
    # Periods come before countries and NER: resolving who is meant in a historical text uses them.
    ("time_periods", "Okresy historyczne"),
    ("countries", "Państwa"),
    ("ner", "NER"),
    ("events", "Wydarzenia"),
    ("tones", "Ton rozdziału"),
    ("offices", "Stanowiska"),
    ("geopolitics", "Relacje geopolityczne"),
    ("chunks", "Chunki"),
    ("chunk_review", "Przegląd chunków"),
    ("embeddings", "Embeddingi"),
)
STAGE_KEYS = tuple(key for key, _ in STAGES)

# A web article has no transcript work; its text is cleaned on its content screen. Every other type keeps the
# transcript list (only youtube, movie and webpage documents show the bar).
_ARTICLE_TYPES = ("webpage",)
_TRANSCRIPT_ONLY = ("chapter_list", "chapter_review", "formatting", "spellcheck")
# Statuses the editor's "Zatwierdź Markdown" and the later embedding steps leave behind.
_CLEANED_STATUSES = ("MD_SIMPLIFIED", "READY_FOR_EMBEDDING", "EMBEDDING_EXIST")


def stage_keys(doc: Document) -> tuple[str, ...]:
    """The stages that apply to this document's type, in order."""
    skipped = _TRANSCRIPT_ONLY if doc.document_type in _ARTICLE_TYPES else ("cleanup",)
    return tuple(key for key in STAGE_KEYS if key not in skipped)


def _cleanup_state(doc: Document) -> tuple[str, str]:
    if not (doc.text_md or doc.text or "").strip():
        return "todo", "brak tekstu"
    if doc.processing_status in _CLEANED_STATUSES:
        return "done", "tekst zatwierdzony"
    return "partial", "tekst pobrany, niezatwierdzony"

_OFFICES_CHECKED = "offices_checked"
_COMBINED_CHECKS = "combined_checks"

# Same list as the reader's readiness checklist (chunk_review_routes._READINESS_OPEN_CHUNK_STATUSES).
_OPEN_CHUNK_STATUSES = ("pending", "needs_reanalysis", "split_requested", "split")

# Per-chapter analyses: result table and the LLM operation that proves a run which found nothing.
_MISSING_SHOWN = 8

_CHAPTER_STAGES = {
    "time_periods": (DocumentTimePeriod, "time_period_classification"),
    "events": (DocumentEvent, "timeline_event_extraction"),
    "tones": (DocumentTone, "tone_classification"),
}


def _missing_note(positions: set[int], titles: dict[int, str]) -> str:
    """``, brak: 11 (Tytuł), 12`` for the missing chapters; empty when none.

    Positions are numbered like ``/ner/:id`` (the numbers the per-chapter buttons use). More than ``_MISSING_SHOWN``
    chapters are shortened to the first few and a count, so the detail stays readable on a long book.
    """
    missing = sorted(positions)
    if not missing:
        return ""
    shown = [f"{pos} ({titles[pos]})" if titles.get(pos) else str(pos) for pos in missing[:_MISSING_SHOWN]]
    more = f" i {len(missing) - _MISSING_SHOWN} kolejnych" if len(missing) > _MISSING_SHOWN else ""
    return f", brak: {', '.join(shown)}{more}"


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


def _spellcheck_state(session, doc_id: int) -> tuple[str, str]:
    # Done = the reviewer decided about at least one word. A model run or a dictionary rewrite alone is only a start.
    decided = session.scalar(
        select(func.count()).select_from(TranscriptSpellcheckMemory)
        .where(cast(TranscriptSpellcheckMemory.document_ids, JSONB).contains([doc_id]))
    )
    if decided:
        return "done", f"zapisane decyzje o słowach: {decided}"
    ran = session.scalar(
        select(LlmUsageLog.id)
        .where(LlmUsageLog.document_id == doc_id, LlmUsageLog.operation == "transcript_spellcheck")
        .limit(1)
    )
    if ran is not None:
        return "partial", "model zaproponował poprawki, brak zapisanych decyzji"
    applied = session.scalar(
        select(TranscriptCorrectionApplication.id)
        .where(TranscriptCorrectionApplication.document_id == doc_id)
        .limit(1)
    )
    if applied is not None:
        return "partial", "zastosowano słownik poprawek, bez sprawdzenia słownikiem i modelem"
    return "todo", "nie sprawdzono"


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


def _checked_chapters(doc: Document, stage: str, expected: set[int]) -> tuple[set[int], set[int]]:
    checks = (doc.analysis_progress_marks or {}).get(_COMBINED_CHECKS, {}).get(stage, {})
    complete = {position for position in expected if checks.get(str(position)) is True}
    retry = {position for position in expected if checks.get(str(position)) is False}
    return complete, retry


def _chapter_stage_state(
    session, doc: Document, stage: str, content: set[int], titles: dict[int, str], expected: set[int],
) -> tuple[str, str, set[int], set[int]]:
    model, operation = _CHAPTER_STAGES[stage]
    complete, retry = _checked_chapters(doc, stage, expected)
    positions = set(session.scalars(select(model.chapter_position).where(model.document_id == doc.id).distinct()))
    if expected == {0} and positions:
        # Older whole-text results can have a reader position or no position at all.
        positions.add(0)
    missing = expected - positions - complete - retry
    if retry:
        return "partial", _retry_note(retry, content) + _missing_note(missing, titles), retry, missing
    if complete:
        checked = len(expected) - len(missing)
        return ("partial" if missing else "done",
                f"sprawdzone rozdziały: {checked} z {len(expected)}" + _missing_note(missing, titles),
                retry, missing)
    if positions and not content:
        return "done", "są wyniki dla całego tekstu", retry, missing
    covered = len(positions & content)
    if content and covered == len(content):
        return "done", f"wyniki w {covered} z {len(content)} rozdziałów", retry, missing
    if positions:
        return ("partial", f"wyniki w {covered} z {len(content)} rozdziałów" + _missing_note(missing, titles),
                retry, missing)
    ran = session.scalar(
        select(LlmUsageLog.id).where(LlmUsageLog.document_id == doc.id, LlmUsageLog.operation == operation).limit(1)
    )
    if ran is not None:
        return "partial", "uruchomione, brak zapisanych wyników", retry, missing
    return "todo", "nie uruchomiono", retry, missing


def _offices_state(
    session, doc: Document, content: set[int], titles: dict[int, str], expected: set[int],
) -> tuple[str, str, set[int], set[int]]:
    found = set(session.scalars(
        select(DocumentOfficeMention.chapter_position).where(DocumentOfficeMention.document_id == doc.id).distinct()
    ))
    positions = found | set((doc.analysis_progress_marks or {}).get(_OFFICES_CHECKED, []))
    missing = expected - positions
    if not positions:
        return "todo", "nie wykrywano", set(), missing
    if not content:
        return "done", "sprawdzony cały tekst", set(), set()
    covered = len(positions & content)
    return ("done" if covered == len(content) else "partial",
            f"sprawdzone rozdziały: {covered} z {len(content)}" + _missing_note(missing, titles), set(), missing)


def _geopolitics_state(
    session, doc: Document, content: set[int], titles: dict[int, str], expected: set[int], complete: set[int], retry: set[int],
) -> tuple[str, str]:
    if retry:
        return "partial", _retry_note(retry, content)
    if complete:
        state = "done" if complete == expected else "partial"
        return (state, f"sprawdzone rozdziały: {len(complete)} z {len(expected)}"
                + _missing_note(expected - complete, titles))
    sources = session.scalar(
        select(func.count()).select_from(GeoEventSource).where(GeoEventSource.document_id == doc.id)
    )
    if sources:
        return "done", f"fragmentów przy wydarzeniach: {sources}"
    ran = session.scalar(
        select(LlmUsageLog.id)
        .where(LlmUsageLog.document_id == doc.id, LlmUsageLog.operation == "geopolitics_event_extraction",
               LlmUsageLog.success.is_(True))
        .limit(1)
    )
    if ran is not None:
        return "done", "sprawdzone, brak wydarzeń"
    return "todo", "nie uruchomiono"


def _chunk_stages(session, doc_id: int) -> dict[str, tuple[str, str]]:
    """Chunks, their review and embeddings, all judged on the newest run that was not superseded."""
    run = session.scalars(
        select(DocumentAnalysisRun)
        .where(DocumentAnalysisRun.document_id == doc_id, DocumentAnalysisRun.status != "superseded")
        .order_by(DocumentAnalysisRun.created_at.desc())
        .limit(1)
    ).first()
    job = session.scalar(
        select(DocumentAnalysisJob.status)
        .where(DocumentAnalysisJob.document_id == doc_id)
        .order_by(DocumentAnalysisJob.created_at.desc())
        .limit(1)
    )
    chunks = [] if run is None else session.execute(
        select(DocumentChunk.id, DocumentChunk.type, DocumentChunk.status).where(DocumentChunk.run_id == run.id)
    ).all()
    # One entry per chunk that has embeddings; None stands for embeddings of the whole document.
    embedded = set(session.scalars(
        select(DocumentEmbedding.chunk_id).where(DocumentEmbedding.document_id == doc_id).distinct()
    ))

    if job in ("queued", "running"):
        split = "partial", "analiza w toku"
    elif chunks:
        kinds = [(label, sum(1 for c in chunks if c.type == kind))
                 for kind, label in (("TEMAT", "temat"), ("REKLAMA", "reklama"), ("SZUM", "szum"), ("ZRODLA", "źródła"))]
        split = "done", f"chunków: {len(chunks)} ({', '.join(f'{label} {n}' for label, n in kinds if n)})"
    elif job == "failed":
        split = "partial", "ostatnia analiza nie powiodła się"
    else:
        split = "todo", "brak chunków"

    opened = sum(1 for c in chunks if c.status in _OPEN_CHUNK_STATUSES)
    approved = [c for c in chunks if c.status == "approved"]
    topics = [c.id for c in approved if c.type == "TEMAT"]  # only these get embeddings
    counts = f"zatwierdzone {len(approved)} z {len(chunks)}"
    if not chunks:
        review = "todo", "brak chunków do przeglądu"
    elif run.status == "reviewed" and not opened:
        review = "done", f"{counts}, przegląd zakończony"
    elif topics or not opened:  # noise is approved automatically, so it alone does not start the review
        review = "partial", f"{counts}, przegląd niezakończony"
    else:
        review = "todo", counts

    covered = len(embedded & set(topics))
    if topics and covered == len(topics):
        vectors = "done", f"{covered} z {len(topics)} zatwierdzonych chunków TEMAT"
    elif covered:
        vectors = "partial", f"{covered} z {len(topics)} zatwierdzonych chunków TEMAT"
    elif embedded and not chunks:
        vectors = "done", "embeddingi całego dokumentu"
    elif embedded:
        vectors = "partial", "są embeddingi, ale nie z obecnych chunków"
    else:
        vectors = "todo", "brak embeddingów"
    return {"chunks": split, "chunk_review": review, "embeddings": vectors}


def analysis_progress(session, doc: Document) -> list[dict]:
    """The stages in order: ``{key, label, state: done|partial|todo, detail, marked_at}``."""
    text = doc.text or ""
    sections = describe_sections(text, stored_types=doc.chapter_types) if text.strip() else []
    titles = {s["position"]: s["title"] for s in sections
              if s["type"] == "TEMAT" and not s["is_preamble"] and s["sentence_count"]}
    content = set(titles)
    expected = {0} if len(sections) == 1 and sections[0]["is_preamble"] else content
    marks = doc.analysis_progress_marks or {}
    chapters = {stage: _chapter_stage_state(session, doc, stage, content, titles, expected) for stage in _CHAPTER_STAGES}
    chapters["offices"] = _offices_state(session, doc, content, titles, expected)
    geo_complete, geo_retry = _checked_chapters(doc, "geopolitics", expected)
    stages_with_chapters = {key: (retry, missing) for key, (_, _, retry, missing) in chapters.items()}
    stages_with_chapters["geopolitics"] = geo_retry, set()

    computed = {
        "metadata": ("todo", "metadane sprawdzone" if "metadata" in marks else "sprawdź metadane dokumentu"),
        "cleanup": _cleanup_state(doc),
        "chapter_list": _chapter_list_state(doc, text),
        "formatting": _formatting_state(text),
        "chapter_review": ("todo", "oznacz ręcznie po sprawdzeniu granic rozdziałów, reklam i szumu"),
        "spellcheck": _spellcheck_state(session, doc.id),
        "countries": _countries_state(session, doc),
        "ner": _ner_state(doc),
        **{stage: (state, detail) for stage, (state, detail, _, _) in chapters.items()},
        "geopolitics": _geopolitics_state(session, doc, content, titles, expected, geo_complete, geo_retry),
        **_chunk_stages(session, doc.id),
    }
    blocked = _blocked_reasons(text)
    applicable = stage_keys(doc)
    return [
        {
            "key": key,
            "label": label,
            "state": "done" if key in marks else computed[key][0],
            "detail": computed[key][1],
            "marked_at": marks.get(key),
            "blocked_reason": blocked.get(key),
            **({"retry_chapters": sorted(stages_with_chapters[key][0]),
                "missing_chapters": sorted(stages_with_chapters[key][1])} if key in stages_with_chapters else {}),
        }
        for key, label in STAGES
        if key in applicable
    ]


def finish_plan(stages: list[dict]) -> list[dict]:
    """The chapter work offered by the NER completion button, in execution order."""
    by_key = {stage["key"]: stage for stage in stages}
    plan = []
    for key in ("time_periods", "events", "tones", "offices", "geopolitics"):
        stage = by_key.get(key, {})
        positions = set(stage.get("retry_chapters", []))
        if key != "geopolitics":
            positions.update(stage.get("missing_chapters", []))
        if positions:
            plan.append({"analysis": key, "label": stage["label"], "chapters": sorted(positions)})
    return plan


def _blocked_reasons(text: str) -> dict[str, str]:
    """Stages that cannot be worked on yet because an earlier stage has not produced what they need.

    Only hard prerequisites are listed (the stage's own endpoint refuses without them); stages that merely work
    better after an earlier one stay open. Paragraph formatting lays paragraphs out inside ``##`` chapters.
    """
    if any(section.heading for section in parse_sections(text)):
        return {}
    return {"formatting": "Najpierw ustal rozdziały (Lista rozdziałów)."}


def record_offices_check(doc: Document, position: int) -> None:
    """Remember that offices were looked for in a chapter, also when none were found."""
    marks = dict(doc.analysis_progress_marks or {})
    marks[_OFFICES_CHECKED] = sorted({*marks.get(_OFFICES_CHECKED, []), position})
    doc.analysis_progress_marks = marks


def record_combined_checks(doc: Document, position: int, checks: dict[str, bool]) -> None:
    """Keep automatic outcomes distinct from manual completion marks and earlier stored proposals."""
    marks = dict(doc.analysis_progress_marks or {})
    combined = dict(marks.get(_COMBINED_CHECKS, {}))
    for stage, complete in checks.items():
        combined[stage] = {**combined.get(stage, {}), str(position): complete}
    marks[_COMBINED_CHECKS] = combined
    doc.analysis_progress_marks = marks


def clear_combined_retry(doc: Document, stage: str, position: int | None = None) -> None:
    """A later successful run of one analysis settles what the combined analysis left to retry.

    ``position`` None means the whole document was analysed.
    """
    marks = doc.analysis_progress_marks
    if not isinstance(marks, dict):
        return
    checks = marks.get(_COMBINED_CHECKS, {}).get(stage, {})
    keys = list(checks) if position is None else [str(position)]
    retried = {key: True for key in keys if checks.get(key) is False}
    if retried:
        doc.analysis_progress_marks = {
            **marks, _COMBINED_CHECKS: {**marks[_COMBINED_CHECKS], stage: {**checks, **retried}},
        }


def _retry_note(retry: set[int], content: set[int]) -> str:
    if not content:
        return "analiza zbiorcza nie dała poprawnego wyniku, uruchom ponownie"
    return f"rozdziały do ponowienia: {', '.join(map(str, sorted(retry)))}"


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
