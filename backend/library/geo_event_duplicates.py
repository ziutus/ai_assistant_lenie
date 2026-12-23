"""Is a proposed world event already in the registry? (ADR-034)

``create_event`` only recognises a repeat with the same title, date and countries. A model re-reading a text words the
title differently, names other countries or reads the date better, so a proposal is first compared with the events
that could be the same occurrence: two safe rules decide the obvious cases, a model judges the rest against a closed
list. Events of every status are candidates, so a rejected one absorbs its repeats and stays rejected. When in doubt
nothing matches: a duplicate is cheaper to fix than two different events merged into one.
"""

import calendar
import datetime
import json
import logging
from dataclasses import dataclass

from sqlalchemy import and_, or_, select

from library import prompt_templates
from library.ai import ai_ask
from library.db.models import Country, GeoEvent, GeoEventParticipant, GeoEventSource
from library.geopolitics_service import add_alias, add_source, content_hash, name_key, normalize_text, search_key
from library.llm_usage.report import usage_report
from library.review_prompt_provenance import remember

logger = logging.getLogger(__name__)

TASK = "world_event_duplicate_check"  # (task, variant) of the prompt in library/prompt_templates.py
OPERATION = "geopolitics_duplicate_check"
MAX_TOKENS = 300
MAX_CANDIDATES = 8
MAX_TEXT_CHARS = 400
# Share of common title words from which an identical quote, date and set of roles mean the same report.
SAME_QUOTE_TITLE_SIMILARITY = 0.6
_STATUS_RANK = {"confirmed": 0, "proposed": 1, "rejected": 2}


@dataclass(frozen=True)
class Report:
    """A candidate event as one document reports it, not yet stored."""

    document_id: int
    title: str
    description: str
    event_date: datetime.date | None
    date_precision: str  # day, month, year or unknown
    participants: tuple[tuple[str, str], ...]  # (country slug, role)
    quote: str


@dataclass
class Match:
    event: GeoEvent
    prompt_version: str | None = None  # set when a model made the call
    usage: dict | None = None


def _period(date: datetime.date | None, precision: str) -> tuple[datetime.date, datetime.date] | None:
    if date is None:
        return None
    if precision == "year":
        return date.replace(month=1, day=1), date.replace(month=12, day=31)
    if precision == "month":
        return date.replace(day=1), date.replace(day=calendar.monthrange(date.year, date.month)[1])
    return date, date


def _dates_overlap(report: Report, event: GeoEvent) -> bool:
    new, old = _period(report.event_date, report.date_precision), _period(event.event_date, event.date_precision)
    return new is not None and old is not None and new[0] <= old[1] and old[0] <= new[1]


def title_similarity(first: str, second: str) -> float:
    """Jaccard similarity of word stems (first five letters), which absorbs most Polish inflection."""
    stems = [{word[:5] for word in search_key(title).split() if len(word) > 2} for title in (first, second)]
    union = stems[0] | stems[1]
    return len(stems[0] & stems[1]) / len(union) if union else 0.0


def _quotes(event: GeoEvent, document_id: int) -> list[str]:
    return [s.anchor_quote for s in event.sources if s.document_id == document_id]


def _quote_overlaps(report: Report, event: GeoEvent) -> bool:
    new = normalize_text(report.quote).casefold()
    for quote in _quotes(event, report.document_id):
        old = normalize_text(quote).casefold()
        if old in new or new in old:
            return True
    return False


def _shares_country(report: Report, event: GeoEvent) -> bool:
    return bool({slug for slug, _ in report.participants} & {p.country.slug for p in event.participants})


def candidates(session, report: Report) -> list[GeoEvent]:
    """Events that could be the reported one, the likeliest first.

    Either the same document already cites the same passage for it, or it shares a country and its date does not
    contradict the report's. An undated side is only comparable within one document.
    """
    conditions = [GeoEvent.id.in_(select(GeoEventSource.event_id).where(GeoEventSource.document_id == report.document_id))]
    if report.event_date is not None:
        shared = (
            select(GeoEventParticipant.event_id)
            .join(Country, Country.id == GeoEventParticipant.country_id)
            .where(Country.slug.in_([slug for slug, _ in report.participants]))
        )
        year = report.event_date.year
        conditions.append(and_(
            GeoEvent.id.in_(shared),
            GeoEvent.event_date.between(datetime.date(year, 1, 1), datetime.date(year, 12, 31)),
        ))
    events = session.scalars(select(GeoEvent).where(or_(*conditions), GeoEvent.is_series.is_(False))).unique().all()

    ranked = []
    for event in events:
        overlap = _quote_overlaps(report, event)
        similarity = title_similarity(report.title, event.title)
        same_document = bool(_quotes(event, report.document_id))
        undated = report.event_date is None or event.event_date is None
        comparable = _shares_country(report, event) and (
            _dates_overlap(report, event) or (same_document and undated)
        )
        if overlap or comparable:
            ranked.append(((not overlap, -similarity, event.event_date != report.event_date, event.id), event))
    return [event for _, event in sorted(ranked, key=lambda item: item[0])]


def _preferred(events: list[GeoEvent]) -> GeoEvent:
    """A confirmed event over a proposed one, a rejected one last, then the oldest."""
    return min(events, key=lambda event: (_STATUS_RANK[event.status], event.id))


def rule_match(report: Report, events: list[GeoEvent]) -> GeoEvent | None:
    """The cases that need no model."""
    key = name_key(report.title)
    digest = content_hash(report.quote)
    roles = set(report.participants)
    matches = []
    for event in events:
        same_name = any(alias.name_key == key for alias in event.aliases) or name_key(event.title) == key
        # The same name: the dates agree, or it is the same passage (an earlier run may have misread its date).
        if same_name and _shares_country(report, event) and (
            _dates_overlap(report, event) or _quote_overlaps(report, event)
        ):
            matches.append(event)
        elif (
            any(content_hash(quote) == digest for quote in _quotes(event, report.document_id))
            and (event.event_date, event.date_precision) == (report.event_date, report.date_precision)
            and {(p.country.slug, p.role) for p in event.participants} == roles
            and title_similarity(report.title, event.title) >= SAME_QUOTE_TITLE_SIMILARITY
        ):
            matches.append(event)
    return _preferred(matches) if matches else None


def _describe(title, description, date, precision, participants, quote) -> dict:
    return {
        "title": title,
        "description": (description or "")[:MAX_TEXT_CHARS],
        "date": date.isoformat() if date else None,
        "date_precision": precision,
        "countries": [f"{slug} ({role})" for slug, role in participants],
        "quote": (quote or "")[:MAX_TEXT_CHARS],
    }


def prompt_variables(report: Report, events: list[GeoEvent]) -> dict:
    listed = []
    for event in events:
        quotes = _quotes(event, report.document_id) or [s.anchor_quote for s in event.sources]
        participants = sorted((p.country.slug, p.role) for p in event.participants)
        listed.append({"id": event.id, **_describe(
            event.title, event.description, event.event_date, event.date_precision, participants,
            quotes[0] if quotes else "",
        )})
    new = _describe(report.title, report.description, report.event_date, report.date_precision,
                    report.participants, report.quote)
    return {
        "report": json.dumps(new, ensure_ascii=False),
        "candidates": json.dumps(listed, ensure_ascii=False, indent=1),
    }


def parse_answer(raw: str, allowed: set[int]) -> int | None:
    """The chosen id; anything but an id from the list is "none"."""
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    try:
        chosen = json.loads(text[start : end + 1]).get("same_as")
    except (ValueError, TypeError, AttributeError):
        return None
    return chosen if isinstance(chosen, int) and not isinstance(chosen, bool) and chosen in allowed else None


def model_match(session, report: Report, events: list[GeoEvent], model: str) -> tuple[GeoEvent | None, str, dict | None]:
    """Ask the model which listed event is the reported one. A failed call matches nothing."""
    events = events[:MAX_CANDIDATES]
    template = prompt_templates.get_active(session, TASK, TASK)
    prompt = prompt_templates.resolve_document_analysis_prompt(TASK, template, **prompt_variables(report, events))
    try:
        response = ai_ask(
            prompt.user, model=model, temperature=0.0, max_token_count=MAX_TOKENS, operation=OPERATION,
            document_id=report.document_id, prompt_version=prompt.label,
        )
    except Exception:
        logger.exception("world event duplicate check failed for document %s", report.document_id)
        return None, prompt.label, None
    by_id = {event.id: event for event in events}
    chosen = parse_answer(response.response_text, set(by_id))
    return by_id.get(chosen), prompt.label, usage_report(getattr(response, "usage", None)).as_dict()


def find_duplicate(session, report: Report, model: str) -> tuple[Match | None, dict | None]:
    """``(match, usage)``; usage is that of the model call, also when it found nothing."""
    events = candidates(session, report)
    if not events:
        return None, None
    event = rule_match(report, events)
    if event is not None:
        return Match(event), None
    event, label, usage = model_match(session, report, events, model)
    return (Match(event, label) if event is not None else None), usage


def attach(session, match: Match, report: Report) -> GeoEvent:
    """Cite the report's passage for the existing event and remember its wording.

    Nothing a reader decided or edited is touched: status, title, date and participants stay.
    """
    event = match.event
    source = add_source(session, event, {"document_id": report.document_id, "quote": report.quote})
    if name_key(report.title) not in {alias.name_key for alias in event.aliases}:
        add_alias(session, event, report.title)
    if match.prompt_version and source is not None:
        remember(event, {f"source:{source.id}:duplicate_match": match.prompt_version})
    session.flush()
    return event
