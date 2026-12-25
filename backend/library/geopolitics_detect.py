"""LLM-assisted proposal of geopolitical events (and their effect on country relations) from a document.

ADR-033. Everything this module writes is ``proposed``: a reader confirms it in the queue.
The model may answer "no relevant event" and may omit the ``relation`` of any event; a
relation is only kept when both countries are participants of the same event, the quote is
found verbatim in the document and the score is in range. A report of an event the registry
already holds (``geo_event_duplicates``) only cites its passage there. One event never yields a
confidence above ``SINGLE_EVENT_CONFIDENCE_CAP``.
"""

import datetime
import json
import logging
import re

from library import app_settings, geo_event_duplicates, prompt_templates
from library.ai import ai_ask
from library.country_gazetteer import detect_countries
from library.db.models import Document
from library.llm_usage.report import combine_usage_reports, usage_report
from library.timeline_events import (
    REFERENCE_INGESTED,
    REFERENCE_PUBLISHED,
    event_reference_source,
    normalize_date_text,
)
from library.geopolitics_service import (
    AXES,
    ROLES,
    GeopoliticsError,
    create_event,
    propose_assessment,
    normalize_text,
    parse_event_date,
    parse_optional_date,
)
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)

TASK = "geopolitics"  # model allowlist of library/llm_model_registry.py
SETTING_KEY = "geopolitics_model"  # household default in app_settings
DEFAULT_MODEL = DEFAULT_LLM_MODEL
VARIANT = "event_extraction"  # (task, variant) of the prompt in library/prompt_templates.py
MAX_FRAGMENT_CHARS = 10_000
MAX_FRAGMENTS = 4
MAX_EVENTS_PER_FRAGMENT = 6
_PRECISION_RANK = {"day": 0, "month": 1, "year": 2}
_YEAR_IN_DATE_RE = re.compile(r"(?<!\d)\d{4}(?!\d)")
_ZERO_PARTS_RE = re.compile(r"(\d{4}(?:-(?!00)\d{2})?)(?:-00)+")


def default_model(session) -> str | None:
    """The saved household choice while it is still allowed, else Bielik, else the first available model."""
    from library.llm_model_registry import is_selectable, selectable_models

    saved = app_settings.get_setting(session, SETTING_KEY)
    if isinstance(saved, str) and is_selectable(saved, TASK):
        return saved
    if is_selectable(DEFAULT_MODEL, TASK):
        return DEFAULT_MODEL
    ids = [item["id"] for item in selectable_models(TASK) if item["available"]]
    return ids[0] if ids else None


def split_fragments(text: str, size: int = MAX_FRAGMENT_CHARS, limit: int = MAX_FRAGMENTS) -> list[str]:
    """Cut at paragraph boundaries; the first ``limit`` fragments only (cost cap)."""
    fragments: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", text):
        if current and len(current) + len(paragraph) + 2 > size:
            fragments.append(current)
            current = ""
            if len(fragments) >= limit:
                return fragments
        while len(paragraph) > size:  # a single oversize paragraph
            fragments.append(paragraph[:size])
            paragraph = paragraph[size:]
            if len(fragments) >= limit:
                return fragments
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current and len(fragments) < limit:
        fragments.append(current)
    return fragments


def analysis_input(session, doc) -> tuple[str, list[str]]:
    """The text the model reads and the countries it may name.

    The text is the one NER uses (``entity_text.document_ner_text``): a transcript's advertisement, noise and
    source chapters are left out, so a sponsor read-out cannot become an "event". The countries come from a copy
    with the channel glossary applied ("państwo z gwiazdką" = Izrael); the prompt and the quote check keep the
    original text, so a quote stays verbatim in the stored document.
    """
    from library.entity_service import apply_channel_glossary_text
    from library.entity_text import document_ner_text

    text = document_ner_text(doc)
    repaired = apply_channel_glossary_text(session, doc.id, text) if text.strip() else text
    return text, [entry.slug for entry in detect_countries(repaired)]


def prompt_variables(fragment: str, slugs: list[str], published: str | None) -> dict:
    """The closed set of variables a prompt template may use (``prompt_templates.VARIABLES``)."""
    return {
        "fragment": fragment,
        "countries": ", ".join(slugs) if slugs else "(brak kandydatów)",
        "reference_date": published or "nieznana",
        "axes": "; ".join(f"{key} ({value['label']})" for key, value in AXES.items()),
        "max_events": MAX_EVENTS_PER_FRAGMENT,
    }


def build_prompt(fragment: str, slugs: list[str], published: str | None, template=None) -> str:
    """Render the prompt: ``template`` (a resolved ``prompt_templates`` row) or the built-in text."""
    template = template or prompt_templates.builtin(prompt_templates.TASK_GEOPOLITICS, VARIANT)
    return prompt_templates.render(template.user, **prompt_variables(fragment, slugs, published))


def preview_variables(session, document_id: int | None) -> tuple[dict, int | None]:
    """Variables for the `/prompt-templates` preview: the first fragment of a real document, else a sample."""
    doc = Document.get_by_id(session, document_id) if isinstance(document_id, int) else None
    text, slugs = analysis_input(session, doc) if doc is not None else ("", [])
    if not text.strip():
        sample = "Przykładowy fragment: Rząd A wprowadził sankcje wobec kraju B."
        return prompt_variables(sample, ["polska", "niemcy"], "2026-01-01"), None
    reference = _reference_date(doc)
    fragment = (split_fragments(text, limit=1) or [text])[0]
    return prompt_variables(fragment, slugs, reference.isoformat() if reference else None), doc.id


def parse_response(raw: str) -> list[dict]:
    """Tolerate code fences and prose around the JSON array; anything unusable gives []."""
    text = (raw or "").strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _quote_in_text(quote: str, haystack: str) -> bool:
    needle = normalize_text(quote).casefold()
    return len(needle) >= 12 and needle in haystack


def detection_summary(doc_id: int, model: str, prompt_version: str) -> dict:
    return {
        "document_id": doc_id,
        "model": model,
        "prompt_version": prompt_version,
        "fragments": 0,
        "candidates": 0,
        "events_created": 0,
        "events_existing": 0,
        "assessments_proposed": 0,
        "assessments_merged": 0,
        "usage": None,
        "dated_from_reference": 0,
        "rejected": {"quote_not_found": 0, "bad_date": 0, "bad_participants": 0, "bad_relation": 0},
        "event_ids": [],
        "assessment_ids": [],
    }


def _add_usage(summary: dict, report: dict) -> None:
    summary["usage"] = combine_usage_reports([summary["usage"], report]) if summary["usage"] else report


def store_fragment_candidates(session, candidates, haystack, summary, *, reference, user_id,
                              reference_source=REFERENCE_PUBLISHED, allowed_countries=None) -> None:
    for item in candidates[:MAX_EVENTS_PER_FRAGMENT]:
        summary["candidates"] += 1
        _store_candidate(
            session, summary["document_id"], item, haystack, summary["model"], user_id, summary,
            reference, summary["prompt_version"], reference_source=reference_source,
            allowed_countries=allowed_countries,
        )


def detect_for_document(session, doc_id: int, *, model: str | None = None, user_id: int | None = None) -> dict:
    doc = Document.get_by_id(session, doc_id)
    if doc is None:
        raise GeopoliticsError("Document not found", 404)
    text, slugs = analysis_input(session, doc)
    if not text.strip():
        raise GeopoliticsError(
            "Document has no text content to analyse (all chapters are advertisement, noise or sources)"
        )
    model = model or default_model(session) or DEFAULT_MODEL
    template = prompt_templates.get_active(session, prompt_templates.TASK_GEOPOLITICS, VARIANT)
    haystack = normalize_text(text).casefold()
    reference = _reference_date(doc)
    published_text = reference.isoformat() if reference else None

    summary = detection_summary(doc_id, model, template.label)
    if not slugs:
        return summary

    for fragment in split_fragments(text):
        summary["fragments"] += 1
        try:
            prompt = build_prompt(fragment, slugs, published_text, template)
        except Exception as exc:  # a saved template is validated, but the built-in/DB text may still fail to render
            raise GeopoliticsError(f"Szablon promptu {template.label} nie renderuje się: {exc}") from exc
        extra = (
            {
                "system_prompt": prompt_templates.render(
                    template.system, **prompt_variables(fragment, slugs, published_text)
                )
            }
            if template.system
            else {}
        )
        response = ai_ask(
            prompt,
            model=model,
            temperature=0.1,
            max_token_count=3000,
            operation="geopolitics_event_extraction",
            document_id=doc_id,
            **extra,
        )
        _add_usage(summary, usage_report(getattr(response, "usage", None)).as_dict())
        store_fragment_candidates(session, parse_response(response.response_text), haystack, summary,
                                  reference=reference, user_id=user_id,
                                  reference_source=event_reference_source(doc))
    return summary


def _reference_date(doc) -> datetime.date | None:
    """When the text was written: its publication date, else the day it was ingested."""
    for name in ("published_on", "ingested_at"):
        value = getattr(doc, name, None)
        if isinstance(value, datetime.datetime):
            return value.date()
        if isinstance(value, datetime.date):
            return value
    return None


def _text_date(phrase: str, reference) -> tuple[datetime.date | None, str | None, bool]:
    """``(date, precision, recognised)`` of the text's own wording.

    ``recognised`` without a date means a period too coarse for an event (a decade, a century, an era).
    """
    parsed = normalize_date_text(phrase, reference)
    if parsed is None:
        return None, None, False
    precision = "day" if parsed["date_precision"] == "unknown" else parsed["date_precision"]
    if precision not in _PRECISION_RANK or parsed["event_date"] is None:
        return None, None, True
    return parsed["event_date"], precision, True


def _resolve_date(item, reference, reference_source=REFERENCE_PUBLISHED) -> tuple[object, str | None, str | None, bool]:
    """Date of a candidate: the model's, else the one read from the text, else the document's.

    Returns (date, precision override, note, taken from the document). The document's date stands in only when the
    candidate names no year at all; a year that cannot be read leaves the event undated. Without a reference date
    an entry with no year stays unusable (the caller rejects it).
    """
    raw = str(item.get("date") or "").strip()
    date_text = normalize_text(str(item.get("date_text") or ""))
    if date_text.casefold() == "null":
        date_text = ""
    # A bare year equal to the document's, stated nowhere in the text, is the model echoing the reference date.
    if reference is not None and raw == str(reference.year) and raw not in f"{date_text} {item.get('quote') or ''}":
        item, raw = {**item, "date": None}, ""
    try:
        parsed, precision = parse_event_date(item.get("date"))
    except GeopoliticsError:
        pass
    else:
        # "2023 r." answered as "2023-01-01" is a year, not the first of January.
        text_date, text_precision, _ = _text_date(date_text, reference)
        if text_date == parsed and _PRECISION_RANK[text_precision] > _PRECISION_RANK[precision]:
            return parsed, text_precision, None, False
        return item.get("date"), None, None, False

    phrase = date_text or raw
    anchor = "daty artykułu" if reference_source != REFERENCE_INGESTED else "daty dodania dokumentu (brak daty publikacji)"
    text_date, text_precision, recognised = _text_date(phrase, reference)
    if text_date is not None:
        note = None
        if not _YEAR_IN_DATE_RE.search(phrase):
            note = f"Data w tekście: „{phrase}”; przeliczona względem {anchor}."
        return text_date, text_precision, note, False

    # "2023-00-00": the unknown parts are zeros. The year is trusted only when the quote states it.
    zeros = _ZERO_PARTS_RE.fullmatch(raw)
    if zeros and zeros.group(1)[:4] in str(item.get("quote") or ""):
        try:
            parse_event_date(zeros.group(1))
            return zeros.group(1), None, None, False
        except GeopoliticsError:
            pass

    if recognised or _YEAR_IN_DATE_RE.search(f"{date_text} {raw}"):
        return None, None, f"Data w tekście: „{phrase}”; nie udało się jej ustalić.", False
    if reference is None:
        raise GeopoliticsError("event date could not be determined")
    taken = (
        "przyjęto datę artykułu." if reference_source != REFERENCE_INGESTED
        else "przyjęto datę dodania dokumentu (brak daty publikacji)."
    )
    note = f"Data w tekście: „{phrase}”; {taken}" if phrase else taken.capitalize()
    return reference, "month", note, True


def _store_candidate(
    session, doc_id, item, haystack, model, user_id, summary, reference=None, prompt_version=None, *,
    reference_source=REFERENCE_PUBLISHED, allowed_countries=None,
) -> None:
    rejected = summary["rejected"]
    quote = normalize_text(str(item.get("quote") or ""))
    if not _quote_in_text(quote, haystack):
        rejected["quote_not_found"] += 1
        return
    try:
        event_date, precision, date_note, from_reference = _resolve_date(item, reference, reference_source)
    except GeopoliticsError:
        rejected["bad_date"] += 1
        return
    if from_reference:
        summary["dated_from_reference"] += 1
    if date_note:
        item = {**item, "description": normalize_text(f"{item.get('description') or ''} {date_note}")}
    participants = []
    entries = item.get("participants")
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        country, role = entry.get("country"), entry.get("role")
        if not isinstance(country, str) or not isinstance(role, str) or role not in ROLES:
            continue
        if allowed_countries is not None and country not in allowed_countries:
            rejected["bad_participants"] += 1
            return
        participants.append((country, role))
    if not participants:
        rejected["bad_participants"] += 1
        return
    title = normalize_text(str(item.get("title") or ""))
    if title:
        parsed_date, parsed_precision = parse_optional_date(event_date)
        report = geo_event_duplicates.Report(
            document_id=doc_id,
            title=title,
            description=str(item.get("description") or ""),
            event_date=parsed_date,
            date_precision=precision if precision and parsed_date else parsed_precision,
            participants=tuple((country.removeprefix("kraj-"), role) for country, role in participants),
            quote=quote,
        )
        match, usage = geo_event_duplicates.find_duplicate(session, report, model)
        if usage:
            _add_usage(summary, usage)
        if match is not None:
            event = geo_event_duplicates.attach(session, match, report)
            summary["event_ids"].append(event.id)
            summary["events_existing"] += 1
            return
    try:
        event, created = create_event(
            session,
            title=title,
            description=str(item.get("description") or ""),
            event_date=event_date,
            date_precision=precision,
            participants=participants,
            source={"document_id": doc_id, "quote": quote},
            detection_method="llm",
            model=model,
            prompt_version=prompt_version,
            user_id=user_id,
        )
    except GeopoliticsError as exc:
        logger.info("geopolitics: candidate rejected: %s", exc.message)
        rejected["bad_participants"] += 1
        return
    summary["event_ids"].append(event.id)
    if not created:
        summary["events_existing"] += 1
        return
    summary["events_created"] += 1

    relation = item.get("relation")
    if not isinstance(relation, dict) or event_date is None:  # an assessment needs a start date
        return
    in_event = {slug for slug, _ in participants}
    if not all(isinstance(relation.get(key), str) and relation[key] in in_event for key in ("from", "to")):
        rejected["bad_relation"] += 1
        return
    try:
        assessment, assessment_created = propose_assessment(
            session,
            from_country=relation["from"],
            to_country=relation["to"],
            axis=relation.get("axis"),
            score=relation.get("score"),
            confidence=relation.get("confidence"),
            valid_from=event.event_date,
            rationale=relation.get("rationale"),
            event_ids=[event.id],
            detection_method="llm",
            model=model,
            prompt_version=prompt_version,
            user_id=user_id,
        )
    except GeopoliticsError as exc:
        logger.info("geopolitics: relation rejected: %s", exc.message)
        rejected["bad_relation"] += 1
        return
    if assessment_created:
        summary["assessments_proposed"] += 1
    else:
        summary["assessments_merged"] += 1
    if assessment.id not in summary["assessment_ids"]:
        summary["assessment_ids"].append(assessment.id)
