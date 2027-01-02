"""HTTP contract for search-rebuild stage 8."""

from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime
import logging
from time import perf_counter

from flask import Blueprint, g, jsonify, request

from library import search_answer
from library.browse_event_transport import browse_execution

from library.db.engine import get_scoped_session
from library.publisher_registry import resolve_publisher
from library.search.audit_repository import parsed_query_to_dict, record_feedback
from library.search.interpretation_need import needs_interpretation
from library.search.name_resolution import resolve_author_name, resolve_discovery_source_name
from library.search.parser import build_parsed_query, parse_search_query
from library.search.trace import (
    MAX_COMMENT, append_answer, filters_to_dict as trace_filters, get_trace, save_trace, set_comment,
)
from library.search.types import (
    MAX_QUERY_LENGTH,
    ParsedSearchQuery,
    SearchFeedback,
    SearchFilters,
    SearchQueryValidationError,
    SearchRequest,
)
from library.search_service import SearchService

logger = logging.getLogger(__name__)
bp = Blueprint("search", __name__)

_REQUEST_FIELDS = {"natural_query", "query", "filters", "limit", "offset", "sort"}
_FILTER_FIELDS = {field.name for field in fields(SearchFilters)}
_DATE_FIELDS = {"published_on_from", "published_on_to"}
_DATETIME_FIELDS = {"ingested_at_from", "ingested_at_to"}


def _json_object() -> dict:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise SearchQueryValidationError("body", "expected a JSON object")
    return payload


def _filters_from_json(payload) -> SearchFilters:
    if payload is None:
        return SearchFilters()
    if not isinstance(payload, dict):
        raise SearchQueryValidationError("filters", "expected an object")
    unknown = set(payload) - _FILTER_FIELDS
    if unknown:
        raise SearchQueryValidationError("filters", f"unknown fields: {', '.join(sorted(unknown))}")
    values = dict(payload)
    try:
        for field_name in _DATE_FIELDS:
            if values.get(field_name) is not None:
                values[field_name] = date.fromisoformat(values[field_name])
        for field_name in _DATETIME_FIELDS:
            if values.get(field_name) is not None:
                values[field_name] = datetime.fromisoformat(values[field_name])
    except (TypeError, ValueError) as exc:
        raise SearchQueryValidationError("filters", "invalid ISO date/datetime") from exc
    return SearchFilters(**values)


def _request_from_json(payload: dict) -> SearchRequest:
    unknown = set(payload) - _REQUEST_FIELDS
    if unknown:
        raise SearchQueryValidationError("body", f"unknown fields: {', '.join(sorted(unknown))}")
    return SearchRequest(
        natural_query=payload.get("natural_query"),
        query=payload.get("query"),
        filters=_filters_from_json(payload.get("filters")),
        limit=payload.get("limit", 10),
        offset=payload.get("offset", 0),
        sort=payload.get("sort", "relevance"),
    )


def _parse_payload(result) -> dict:
    return {
        "search_id": result.interpretation_log_id,
        "interpretation": parsed_query_to_dict(result.parsed_query),
        "status": result.status.value,
        "fallback_used": result.fallback_used,
        "model": result.model,
        "error_code": result.error_code,
    }


def _direct_response(parsed: ParsedSearchQuery, status: str) -> dict:
    """Response header of a search that did not call the interpreting model."""
    return {
        "search_id": None,
        "interpretation": parsed_query_to_dict(parsed),
        "status": status,
        "fallback_used": False,
        "model": None,
        "error_code": None,
    }


def _ambiguities(session, parsed: ParsedSearchQuery) -> list[dict]:
    """Return all N>1 name resolutions; resolver failure degrades safely."""
    checks = []
    try:
        if parsed.author_name:
            checks.append(("author_name", resolve_author_name(session, parsed.author_name)))
        if parsed.publisher_name or parsed.publisher_domain:
            checks.append(("publisher", resolve_publisher(
                session, name=parsed.publisher_name, domain=parsed.publisher_domain,
            )))
        if parsed.discovery_source_name:
            checks.append(("discovery_source_name", resolve_discovery_source_name(
                session, parsed.discovery_source_name,
            )))
    except Exception:
        logger.exception("Name resolution failed; continuing with SQL filter fallback")
        return []
    return [
        {"field": field_name, "count": resolution.count}
        for field_name, resolution in checks if resolution.count > 1
    ]


@bp.post("/search/parse")
def parse_search():
    try:
        payload = _json_object()
        if set(payload) != {"natural_query"}:
            raise SearchQueryValidationError("body", "expected only natural_query")
        natural_query = payload.get("natural_query")
        if not isinstance(natural_query, str) or not natural_query.strip():
            raise SearchQueryValidationError("natural_query", "expected non-empty string")
    except SearchQueryValidationError as exc:
        return jsonify({"status": "error", "field": exc.field, "message": str(exc)}), 400
    return jsonify(_parse_payload(parse_search_query(natural_query))), 200


def _positive_id(value, field_name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 0 < value <= 2**31 - 1:
        raise SearchQueryValidationError(field_name, "expected a positive integer")
    return value


def _interpretation_trace(result) -> dict:
    return {
        "model": result.model, "prompt_version": result.prompt_version, "status": result.status.value,
        "fallback_used": result.fallback_used, "error_code": result.error_code,
        "error_message": (result.error_message or "")[:500] or None, "raw_response": result.raw_response,
        "parsed": parsed_query_to_dict(result.parsed_query), "latency_ms": result.llm_latency_ms,
    }


def _store_trace(trace: dict, response: dict, started: float) -> None:
    """Save the trace and tell the client its id; a trace problem never changes the search outcome."""
    try:
        timings = trace.setdefault("timings_ms", {})
        timings["total"] = round((perf_counter() - started) * 1000)
        execution = trace.get("execution") or {}
        trace_id = save_trace(trace, interpretation_log_id=response["search_id"])
        response["trace_id"] = trace_id
        response["trace_summary"] = {
            "natural_query": trace["request"]["natural_query"], "executed_query": execution.get("query"),
            "kind": execution.get("kind"), "embedding_model": execution.get("embedding_model"),
            "embedding_status": execution.get("embedding_status"),
            "lexical_count": len(trace.get("lexical") or []), "semantic_count": len(trace.get("semantic") or []),
            "timings_ms": timings,
        }
    except Exception:
        logger.exception("Search trace could not be prepared")
        response["trace_id"] = None


@bp.post("/search")
@browse_execution("search")
def execute_search():
    started = perf_counter()
    try:
        payload = {key: value for key, value in _json_object().items() if key != "telemetry"}
        origin_trace_id = _positive_id(payload.pop("origin_trace_id", None), "origin_trace_id")
        search_request = _request_from_json(payload)
    except SearchQueryValidationError as exc:
        return jsonify({"status": "error", "field": exc.field, "message": str(exc)}), 400

    g.browse_event.update(
        execution_mode="natural" if search_request.is_natural else "explicit",
        page_size=search_request.limit, offset=search_request.offset,
    )
    interpretation_trace = None
    if search_request.is_natural and needs_interpretation(search_request.natural_query):
        parse_result = parse_search_query(search_request.natural_query)
        parsed = parse_result.parsed_query
        limit, offset = search_request.limit, search_request.offset
        sort = parsed.sort
        response = _parse_payload(parse_result)
        interpretation_trace = _interpretation_trace(parse_result)
    elif search_request.is_natural:
        parsed = ParsedSearchQuery(
            query=search_request.natural_query[:MAX_QUERY_LENGTH],
            interpretation_summary="Pytanie bez filtrów: wyszukano wprost, bez interpretacji modelem.",
        )
        limit, offset, sort = search_request.limit, search_request.offset, parsed.sort
        response = _direct_response(parsed, "skipped")
    else:
        parsed = ParsedSearchQuery(
            query=search_request.query,
            **{field.name: getattr(search_request.filters, field.name) for field in fields(SearchFilters)},
            sort=search_request.sort,
            interpretation_summary="Jawne kryteria wyszukiwania (bez interpretacji LLM).",
        )
        limit, offset, sort = search_request.limit, search_request.offset, search_request.sort
        response = _direct_response(parsed, "explicit")

    trace = {
        "request": {
            "mode": "natural" if search_request.is_natural else "explicit",
            "natural_query": search_request.natural_query, "query": search_request.query,
            "filters": None if search_request.is_natural else trace_filters(search_request.filters),
            "limit": limit, "offset": offset, "sort": sort.value, "origin_trace_id": origin_trace_id,
        },
        "interpretation": interpretation_trace,
        "timings_ms": {"interpretation": round((perf_counter() - started) * 1000)} if interpretation_trace else {},
    }
    applied = parsed_query_to_dict(parsed)
    g.browse_event.update(
        filters={key: applied[key] for key in _FILTER_FIELDS}, effective_query=parsed.query,
        sort=sort.value, interpretation_log_id=response["search_id"],
    )
    ambiguities = _ambiguities(get_scoped_session(), parsed)
    if parsed.clarification_required or ambiguities:
        g.browse_event.update(execution_mode="clarification", filters={}, effective_query=None)
        response.update({
            "results": [],
            "pagination": {
                "limit": limit, "offset": offset, "returned": 0, "has_more": False,
            },
            "clarification_required": True,
            "clarification_question": parsed.clarification_question,
            "ambiguities": ambiguities,
        })
        trace["execution"] = {
            "kind": "clarification", "query": None, "question": parsed.clarification_question,
            "ambiguities": ambiguities,
        }
        _store_trace(trace, response, started)
        return jsonify(response), 200

    try:
        results_with_sentinel = SearchService(get_scoped_session()).search(
            parsed.query, parsed.to_filters(), limit=limit + 1, offset=offset, sort=sort, trace=trace,
        )
    except Exception as exc:
        trace.setdefault("execution", {})["error"] = type(exc).__name__
        _store_trace(trace, response, started)
        if not isinstance(exc, RuntimeError):
            raise
        logger.exception("Search execution failed")
        return jsonify({"status": "error", "message": "Search execution failed",
                        "trace_id": response["trace_id"]}), 503

    has_more = len(results_with_sentinel) > limit
    results = results_with_sentinel[:limit]
    response.update({
        "results": results,
        "pagination": {
            "limit": limit, "offset": offset, "returned": len(results), "has_more": has_more,
        },
        "clarification_required": False,
        "clarification_question": None,
        "ambiguities": [],
    })
    trace["returned"] = [item.get("document_id") or item.get("id") for item in results]
    positions = {document_id: offset + index for index, document_id in enumerate(trace["returned"], start=1)}
    for row in trace.get("ranking") or []:
        row["shown_position"] = positions.get(row["document_id"])
    _store_trace(trace, response, started)
    return jsonify(response), 200


@bp.get("/search/traces/<int:trace_id>")
def read_search_trace(trace_id: int):
    try:
        trace = get_trace(trace_id)
    except Exception:
        logger.exception("Reading search trace failed")
        return jsonify({"status": "error", "message": "Nie udało się odczytać śladu wyszukiwania."}), 503
    if trace is None:
        return jsonify({"status": "error", "message": "Brak śladu (nieznany numer lub minęło 30 dni)."}), 404
    return jsonify(trace)


@bp.put("/search/traces/<int:trace_id>/comment")
def comment_search_trace(trace_id: int):
    payload = request.get_json(silent=True)
    comment = payload.get("comment") if isinstance(payload, dict) else None
    if not isinstance(payload, dict) or set(payload) != {"comment"} or not isinstance(comment, str) \
            or len(comment) > MAX_COMMENT:
        return jsonify({"status": "error", "message": f"Podaj komentarz do {MAX_COMMENT} znaków."}), 400
    stored = set_comment(trace_id, comment)
    if stored is None:
        return jsonify({"status": "error", "message": "Nie udało się zapisać komentarza."}), 503
    if not stored:
        return jsonify({"status": "error", "message": "Brak śladu wyszukiwania."}), 404
    return jsonify({"status": "success", "trace_id": trace_id})


@bp.get("/search/answer/models")
def search_answer_models():
    return jsonify(search_answer.model_options())


@bp.post("/search/answer")
def answer_search():
    payload = request.get_json(silent=True)
    required = {"question", "document_ids", "model"}
    if not isinstance(payload, dict) or not required <= set(payload) <= required | {"trace_id"}:
        return jsonify({"message": "Podaj pytanie, źródła i model odpowiedzi."}), 400
    question, document_ids, model = payload["question"], payload["document_ids"], payload["model"]
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= search_answer.MAX_QUESTION_LENGTH:
        return jsonify({"message": "Pytanie musi zawierać od 1 do 2000 znaków."}), 400
    if (
        not isinstance(document_ids, list)
        or not 1 <= len(document_ids) <= search_answer.MAX_SOURCES
        or any(type(doc_id) is not int or not 0 < doc_id <= 2**31 - 1 for doc_id in document_ids)
        or len(set(document_ids)) != len(document_ids)
    ):
        return jsonify({"message": f"Wybierz od 1 do {search_answer.MAX_SOURCES} różnych źródeł."}), 400
    if not isinstance(model, str) or not model.strip():
        return jsonify({"message": "Wybierz model odpowiedzi."}), 400
    trace_id = payload.get("trace_id")
    if trace_id is not None and (type(trace_id) is not int or not 0 < trace_id <= 2**31 - 1):
        return jsonify({"message": "Niepoprawny numer wyszukiwania."}), 400
    started = perf_counter()
    body, status, error = _generate_answer(question.strip(), document_ids, model)
    if trace_id is not None:
        append_answer(trace_id, {
            "question": question.strip(), "model": model, "requested_document_ids": document_ids,
            "latency_ms": round((perf_counter() - started) * 1000), "error": error,
            **({key: body[key] for key in ("prompt_version", "paragraphs", "sources", "skipped_source_ids")
                if key in body}),
        })
    return jsonify(body), status


def _generate_answer(question: str, document_ids: list[int], model: str) -> tuple[dict, int, str | None]:
    try:
        return search_answer.answer(get_scoped_session(), question, document_ids, model), 200, None
    except search_answer.ModelUnavailable:
        return {"message": "Wybierz dostępny model odpowiedzi."}, 400, "model_unavailable"
    except search_answer.NoSourceText:
        return {"message": "Brak dostępnego tekstu w wybranych źródłach dla tego modelu."}, 422, "no_source_text"
    except search_answer.InvalidAnswer:
        return ({"message": "Model zwrócił odpowiedź bez poprawnych odwołań do dokumentów. Spróbuj ponownie."},
                502, "invalid_answer")
    except Exception as exc:
        logger.exception("Search answer failed")
        return ({"message": "Przygotowanie odpowiedzi się nie powiodło. Spróbuj ponownie."},
                502, type(exc).__name__)


@bp.post("/search/<int:search_id>/feedback")
@browse_execution("search", correction=True)
def search_feedback(search_id: int):
    try:
        payload = _json_object()
        unknown = set(payload) - {"verdict", "comment", "corrected_query", "telemetry"}
        if unknown:
            raise SearchQueryValidationError("body", f"unknown fields: {', '.join(sorted(unknown))}")
        corrected = payload.get("corrected_query")
        if corrected is not None and not isinstance(corrected, dict):
            raise SearchQueryValidationError("corrected_query", "expected an object")
        feedback = SearchFeedback(
            verdict=payload.get("verdict"),
            comment=payload.get("comment"),
            corrected_query=build_parsed_query(corrected) if corrected is not None else None,
        )
    except (SearchQueryValidationError, TypeError, ValueError) as exc:
        field = exc.field if isinstance(exc, SearchQueryValidationError) else "corrected_query"
        return jsonify({"status": "error", "field": field, "message": str(exc)}), 400
    if feedback.corrected_query:
        applied = parsed_query_to_dict(feedback.corrected_query)
        g.browse_event.update(
            filters={key: applied[key] for key in _FILTER_FIELDS},
            query_text=corrected.get("query"), effective_query=feedback.corrected_query.query,
            sort=feedback.corrected_query.sort.value,
        )
    if not record_feedback(search_id, feedback):
        return jsonify({"status": "error", "message": "Search interpretation not found"}), 404
    g.browse_event["interpretation_log_id"] = search_id
    return jsonify({"status": "success", "search_id": search_id}), 200
