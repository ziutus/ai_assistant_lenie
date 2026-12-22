"""Natural-language search query parser (stage 4 of the search-rebuild plan).

Standalone module, independent of the Slack bot's test command parser.
``parse_search_query()`` always returns a usable ``ParsedSearchQuery`` — on
any failure (LLM error, invalid JSON, a response that fails domain
validation) it synthesizes a fallback query using the raw text verbatim, so
callers never have to special-case "the parser failed". ``result.status``
and the audit row written for every attempt carry the real outcome.

The LLM interprets free text into names and dates; it never resolves names
to database identifiers (that is stage 7) and it never sees or produces SQL.
The user's raw text is passed only as the user-role message content — never
concatenated into the system prompt — so injected instructions in the query
text stay inert text to interpret, not commands to follow.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import date, datetime

from library import prompt_templates
from library.ai import ai_ask
from library.config_loader import load_config
from library.db.engine import get_session
from library.models.stalker_document_type import StalkerDocumentType
from library.search.audit_repository import record_interpretation
from library.search.temporal import TemporalRelation, enrich_subject_period
from library.search.types import (
    MAX_QUERY_LENGTH,
    InterpretationStatus,
    ModelConfidence,
    ParsedSearchQuery,
    SearchQueryValidationError,
    SearchSort,
    normalize_date_range,
    normalize_datetime_range,
    normalize_year_range,
)
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)

DEFAULT_PARSER_MODEL = DEFAULT_LLM_MODEL
PARSER_VERSION = "1"
PARSE_OPERATION = prompt_templates.TASK_SEARCH_QUERY_PARSE

_DOCUMENT_TYPE_VALUES = sorted(member.name for member in StalkerDocumentType)
_SORT_VALUES = [member.value for member in SearchSort]
_CONFIDENCE_VALUES = [member.value for member in ModelConfidence]
_RELATION_VALUES = [member.value for member in TemporalRelation]

FALLBACK_SUMMARY = "Nie udało się zinterpretować zapytania — wyszukiwanie po dosłownej frazie."


def system_prompt_variables() -> dict[str, str]:
    # Keep the original display format and share the accepted values with the response schema.
    return {
        "temporal_relations": str(_RELATION_VALUES),
        "document_types": str(_DOCUMENT_TYPE_VALUES),
        "sort_values": str(_SORT_VALUES),
        "confidence_values": str(_CONFIDENCE_VALUES),
    }


_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "parsed_search_query",
        "schema": {
            "type": "object",
            "properties": {
                "query": {"type": ["string", "null"]},
                "author_name": {"type": ["string", "null"]},
                "publisher_name": {"type": ["string", "null"]},
                "publisher_domain": {"type": ["string", "null"]},
                "discovery_source_name": {"type": ["string", "null"]},
                "collection_name": {"type": ["string", "null"]},
                "published_on_from": {"type": ["string", "null"]},
                "published_on_to": {"type": ["string", "null"]},
                "ingested_at_from": {"type": ["string", "null"]},
                "ingested_at_to": {"type": ["string", "null"]},
                "subject_period_start_year": {"type": ["integer", "null"]},
                "subject_period_end_year": {"type": ["integer", "null"]},
                "subject_period_relation": {"type": ["string", "null"], "enum": [*_RELATION_VALUES, None]},
                "subject_period_anchor_text": {"type": ["string", "null"]},
                "temporal_expression": {"type": ["string", "null"]},
                "document_types": {"type": "array", "items": {"type": "string", "enum": _DOCUMENT_TYPE_VALUES}},
                "languages": {"type": "array", "items": {"type": "string"}},
                "sort": {"type": "string", "enum": _SORT_VALUES},
                "interpretation_summary": {"type": "string"},
                "warnings": {"type": "array", "items": {"type": "string"}},
                "clarification_required": {"type": "boolean"},
                "clarification_question": {"type": ["string", "null"]},
                "model_confidence": {"type": "string", "enum": _CONFIDENCE_VALUES},
            },
            "required": [
                "query", "author_name", "publisher_name", "publisher_domain",
                "discovery_source_name", "collection_name",
                "published_on_from", "published_on_to", "ingested_at_from", "ingested_at_to",
                "subject_period_start_year", "subject_period_end_year",
                "subject_period_relation", "subject_period_anchor_text", "temporal_expression",
                "document_types", "languages", "sort", "interpretation_summary", "warnings",
                "clarification_required", "clarification_question", "model_confidence",
            ],
            "additionalProperties": False,
        },
    },
}

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class SearchQueryParseResult:
    """Outcome of one parse attempt — always carries a usable parsed_query."""

    parsed_query: ParsedSearchQuery
    status: InterpretationStatus
    fallback_used: bool
    interpretation_log_id: int | None
    model: str
    raw_response: str | None
    error_code: str | None
    error_message: str | None
    llm_latency_ms: int | None
    usage: object | None  # UsageRecord from library.llm_usage.recorder; duck-typed here


def _strip_code_fence(raw: str) -> str:
    fence = _FENCE_RE.fullmatch(raw.strip())
    return fence.group(1).strip() if fence else raw.strip()


def _repair_truncated_object(raw: str) -> str | None:
    """Best-effort close of a truncated JSON object (open strings/brackets)."""
    start = raw.find("{")
    if start < 0:
        return None
    text = raw[start:]
    in_string = escaped = False
    stack: list[str] = []
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "{[":
            stack.append(character)
        elif character in "}]" and stack:
            stack.pop()
    if in_string:
        text += '"'
    text = text.rstrip().rstrip(",")
    closers = {"{": "}", "[": "]"}
    return text + "".join(closers[bracket] for bracket in reversed(stack))


def _extract_json(raw_response: str) -> dict | None:
    """Parse the model's JSON object, recovering from a truncated response."""
    raw = _strip_code_fence(raw_response or "")
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        repaired = _repair_truncated_object(raw)
        try:
            payload = json.loads(repaired) if repaired is not None else None
        except (json.JSONDecodeError, TypeError):
            payload = None
    return payload if isinstance(payload, dict) else None


def _parse_date(value) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SearchQueryValidationError("published_on", f"expected ISO date string or null, got {type(value).__name__}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SearchQueryValidationError("published_on", f"invalid ISO date {value!r}") from exc


def _parse_datetime(value) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise SearchQueryValidationError("ingested_at", f"expected ISO datetime string or null, got {type(value).__name__}")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise SearchQueryValidationError("ingested_at", f"invalid ISO datetime {value!r}") from exc


def _is_plain_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def build_parsed_query(payload: dict) -> ParsedSearchQuery:
    """Validate and normalize the LLM's JSON into a ParsedSearchQuery.

    Reversed ranges are swapped (with a Polish warning) before construction,
    since the frozen dataclass rejects them outright. Every other field is
    handed to ParsedSearchQuery as-is — its own __post_init__ validators are
    the single source of truth for what a legal value looks like.
    """
    if not isinstance(payload, dict):
        raise SearchQueryValidationError("response", f"expected a JSON object, got {type(payload).__name__}")

    published_on_from = _parse_date(payload.get("published_on_from"))
    published_on_to = _parse_date(payload.get("published_on_to"))
    published_on_from, published_on_to, published_warning = normalize_date_range(
        published_on_from, published_on_to,
    )

    ingested_at_from = _parse_datetime(payload.get("ingested_at_from"))
    ingested_at_to = _parse_datetime(payload.get("ingested_at_to"))
    ingested_at_from, ingested_at_to, ingested_warning = normalize_datetime_range(
        ingested_at_from, ingested_at_to,
    )

    start_year = payload.get("subject_period_start_year")
    end_year = payload.get("subject_period_end_year")
    year_warning = None
    if _is_plain_int(start_year) and _is_plain_int(end_year):
        start_year, end_year, year_warning = normalize_year_range(start_year, end_year)

    # Fallback only: when the LLM left both bounds null but recognized a
    # known historical anchor it wasn't sure of the year for, resolve the
    # year deterministically here instead of trusting model arithmetic.
    # An explicit numeric year from the LLM is never overridden.
    start_year, end_year, anchor_warning = enrich_subject_period(
        start_year=start_year,
        end_year=end_year,
        relation=payload.get("subject_period_relation"),
        anchor_text=payload.get("subject_period_anchor_text"),
    )

    warnings = list(payload.get("warnings") or [])
    for warning in (published_warning, ingested_warning, year_warning, anchor_warning):
        if warning:
            warnings.append(warning)

    return ParsedSearchQuery(
        query=payload.get("query"),
        author_name=payload.get("author_name"),
        publisher_name=payload.get("publisher_name"),
        publisher_domain=payload.get("publisher_domain"),
        discovery_source_name=payload.get("discovery_source_name"),
        collection_name=payload.get("collection_name"),
        published_on_from=published_on_from,
        published_on_to=published_on_to,
        ingested_at_from=ingested_at_from,
        ingested_at_to=ingested_at_to,
        subject_period_start_year=start_year,
        subject_period_end_year=end_year,
        temporal_expression=payload.get("temporal_expression"),
        document_types=tuple(payload.get("document_types") or ()),
        languages=tuple(payload.get("languages") or ()),
        sort=payload.get("sort") or SearchSort.RELEVANCE,
        interpretation_summary=payload.get("interpretation_summary") or "",
        warnings=tuple(warnings),
        clarification_required=payload.get("clarification_required", False),
        clarification_question=payload.get("clarification_question"),
        model_confidence=payload.get("model_confidence") or ModelConfidence.MEDIUM,
    )


def _fallback_query(raw_query: str) -> ParsedSearchQuery:
    """A query that always constructs: the raw text verbatim, nothing else."""
    query_text = raw_query.strip() or None
    if query_text is not None and len(query_text) > MAX_QUERY_LENGTH:
        query_text = query_text[:MAX_QUERY_LENGTH]
    return ParsedSearchQuery(
        query=query_text,
        interpretation_summary=FALLBACK_SUMMARY,
        warnings=(FALLBACK_SUMMARY,),
        model_confidence=ModelConfidence.LOW,
    )


def _default_model() -> str:
    return load_config().get("SEARCH_QUERY_PARSER_MODEL") or DEFAULT_PARSER_MODEL


def _resolve_system_prompt() -> tuple[str, str]:
    task, variant = prompt_templates.TASK_SEARCH_QUERY_PARSE, prompt_templates.SEARCH_QUERY_VARIANT
    try:
        with get_session() as session:
            template = prompt_templates.get_active(session, task, variant)
        if template.id is not None:
            return prompt_templates.render_search_query_system(template.system, template.user), template.label
    except (Exception, SystemExit) as exc:
        logger.warning("Search query parse: using built-in prompt after template failure (%s)", type(exc).__name__)

    template = prompt_templates.builtin(task, variant)
    return prompt_templates.render(template.system, **system_prompt_variables()), template.label


def parse_search_query(raw_query: str, *, model: str | None = None) -> SearchQueryParseResult:
    """Interpret one natural-language query; never raises, never blocks search.

    Every attempt — success, ambiguous, invalid JSON, failed validation, or
    an LLM call that raised — writes exactly one search_interpretation_logs
    row and returns a ParsedSearchQuery the caller can hand straight to
    SearchService. A failed interpretation degrades to a literal-phrase
    fallback rather than surfacing an error to the search path.
    """
    selected_model = model or _default_model()
    system_prompt, prompt_version = _resolve_system_prompt()
    started = time.monotonic()
    try:
        response = ai_ask(
            raw_query,
            model=selected_model,
            temperature=0.0,
            max_token_count=800,
            system_prompt=system_prompt,
            response_format=_RESPONSE_SCHEMA,
            operation=PARSE_OPERATION,
            prompt_version=prompt_version,
        )
    except Exception as exc:
        llm_latency_ms = int((time.monotonic() - started) * 1000)
        logger.warning("Search query parse: LLM call failed (%s)", type(exc).__name__)
        log_id = record_interpretation(
            raw_query=raw_query,
            status=InterpretationStatus.LLM_ERROR,
            model=selected_model,
            parser_version=PARSER_VERSION,
            prompt_version=prompt_version,
            error_code=type(exc).__name__,
            error_message=str(exc),
            fallback_used=True,
            llm_latency_ms=llm_latency_ms,
        )
        return SearchQueryParseResult(
            parsed_query=_fallback_query(raw_query),
            status=InterpretationStatus.LLM_ERROR,
            fallback_used=True,
            interpretation_log_id=log_id,
            model=selected_model,
            raw_response=None,
            error_code=type(exc).__name__,
            error_message=str(exc),
            llm_latency_ms=llm_latency_ms,
            usage=None,
        )

    llm_latency_ms = int((time.monotonic() - started) * 1000)
    raw_text = response.response_text or ""
    payload = _extract_json(raw_text)

    if payload is None:
        log_id = record_interpretation(
            raw_query=raw_query,
            status=InterpretationStatus.INVALID_JSON,
            model=selected_model,
            parser_version=PARSER_VERSION,
            prompt_version=prompt_version,
            raw_response=raw_text,
            fallback_used=True,
            llm_latency_ms=llm_latency_ms,
        )
        return SearchQueryParseResult(
            parsed_query=_fallback_query(raw_query),
            status=InterpretationStatus.INVALID_JSON,
            fallback_used=True,
            interpretation_log_id=log_id,
            model=selected_model,
            raw_response=raw_text,
            error_code="invalid_json",
            error_message="LLM response was not parsable JSON",
            llm_latency_ms=llm_latency_ms,
            usage=response.usage,
        )

    try:
        parsed = build_parsed_query(payload)
    except SearchQueryValidationError as exc:
        log_id = record_interpretation(
            raw_query=raw_query,
            status=InterpretationStatus.VALIDATION_ERROR,
            model=selected_model,
            parser_version=PARSER_VERSION,
            prompt_version=prompt_version,
            raw_response=raw_text,
            parsed_query=payload,
            error_code=exc.field,
            error_message=str(exc),
            fallback_used=True,
            llm_latency_ms=llm_latency_ms,
        )
        return SearchQueryParseResult(
            parsed_query=_fallback_query(raw_query),
            status=InterpretationStatus.VALIDATION_ERROR,
            fallback_used=True,
            interpretation_log_id=log_id,
            model=selected_model,
            raw_response=raw_text,
            error_code=exc.field,
            error_message=str(exc),
            llm_latency_ms=llm_latency_ms,
            usage=response.usage,
        )

    status = InterpretationStatus.AMBIGUOUS if parsed.clarification_required else InterpretationStatus.PARSED
    fallback_used = (
        status is InterpretationStatus.PARSED
        and parsed.query is None
        and parsed.sort is SearchSort.RELEVANCE
        and parsed.to_filters().is_empty()
    )
    if fallback_used:
        topic = re.sub(r"^co\s+(?:wiemy|wiadomo)\s+o\s+", "", raw_query.strip(), flags=re.IGNORECASE)
        query = _fallback_query(topic.rstrip(" ?") or raw_query).query
        parsed = replace(parsed, query=query, warnings=(*parsed.warnings, FALLBACK_SUMMARY))
    log_id = record_interpretation(
        raw_query=raw_query,
        status=status,
        model=selected_model,
        parser_version=PARSER_VERSION,
        prompt_version=prompt_version,
        raw_response=raw_text,
        parsed_query=parsed,
        fallback_used=fallback_used,
        llm_latency_ms=llm_latency_ms,
    )
    return SearchQueryParseResult(
        parsed_query=parsed,
        status=status,
        fallback_used=fallback_used,
        interpretation_log_id=log_id,
        model=selected_model,
        raw_response=raw_text,
        error_code=None,
        error_message=None,
        llm_latency_ms=llm_latency_ms,
        usage=response.usage,
    )
