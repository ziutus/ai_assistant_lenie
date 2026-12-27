"""Search traces: what the system did with one query, from the question to the shown results.

One ``search_traces`` row per ``POST /search`` execution, natural or explicit. Its id is the identifier
the user hands to an agent ("przeanalizuj wyszukiwanie #123"); ``GET /search/traces/<id>`` returns the
whole record. No model is called here.

Writes use their own short session and never raise: a failed trace costs the trace, not the search.

The stored JSON may hold titles and fragments of private documents. ``get_trace()`` is the only way out,
and it strips them (also for documents deleted or marked private after the search), because the reader of a
trace is typically an agent running on an external model.
"""

import copy
import json
import logging
from dataclasses import fields
from datetime import date, datetime

from sqlalchemy import delete, func, select, text, update

from library.db.engine import get_session
from library.db.models import Document, SearchInterpretationLog, SearchTrace

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_SNIPPET = 200
MAX_CANDIDATES = 40
MAX_RAW_RESPONSE = 8_000
MAX_COMMENT = 2_000
MAX_ANSWERS = 3
MAX_TRACE_BYTES = 120_000
_WRITE_TIMEOUT_MS = 2000
_CANDIDATE_LISTS = ("lexical", "semantic", "ranking")


def snippet(value: str | None, tokens=()) -> str:
    """Short excerpt around the first query token found, else the beginning."""
    value = " ".join((value or "").split())
    lowered = value.casefold()
    hits = [position for position in (lowered.find(token) for token in tokens) if position >= 0]
    start = max(min(hits) - MAX_SNIPPET // 4, 0) if hits else 0
    return value[start:start + MAX_SNIPPET]


def filters_to_dict(filters) -> dict:
    """The filters that reach SQL, without the unset ones."""
    result = {}
    for field in fields(filters):
        value = getattr(filters, field.name)
        if value in (None, (), "", False):
            continue
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        elif isinstance(value, tuple):
            value = list(value)
        result[field.name] = value
    return result


def _size(trace: dict) -> int:
    return len(json.dumps(trace, ensure_ascii=False, default=str).encode("utf-8"))


def limit_size(trace: dict) -> dict:
    """Cap the candidate lists, then drop fragments, then shorten lists until the record fits."""
    for name in _CANDIDATE_LISTS:
        if len(trace.get(name) or []) > MAX_CANDIDATES:
            trace[name] = trace[name][:MAX_CANDIDATES]
            trace["truncated"] = True
    interpretation = trace.get("interpretation") or {}
    if len(interpretation.get("raw_response") or "") > MAX_RAW_RESPONSE:
        interpretation["raw_response"] = interpretation["raw_response"][:MAX_RAW_RESPONSE]
        trace["truncated"] = True
    if _size(trace) > MAX_TRACE_BYTES:
        trace["truncated"] = True
        for name in _CANDIDATE_LISTS:
            for item in trace.get(name) or []:
                item.pop("snippet", None)
    while _size(trace) > MAX_TRACE_BYTES and any(trace.get(name) for name in _CANDIDATE_LISTS):
        for name in _CANDIDATE_LISTS:
            trace[name] = (trace.get(name) or [])[: len(trace.get(name) or []) // 2]
    return trace


def _write(operation: str, action, session_factory):
    session = None
    try:
        session = (session_factory or get_session)()
        session.execute(text(f"SET LOCAL statement_timeout = {_WRITE_TIMEOUT_MS}"))
        result = action(session)
        session.commit()
        return result
    except (SystemExit, Exception):
        # SystemExit: config_loader.require() exits when the DB config is missing.
        logger.exception("Search trace: %s failed", operation)
        if session is not None:
            try:
                session.rollback()
            except Exception:
                logger.exception("Search trace: rollback failed")
        return None
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                logger.exception("Search trace: closing the session failed")


def save_trace(trace: dict, *, interpretation_log_id: int | None = None, session_factory=None) -> int | None:
    """Persist one trace; return its id, or None when it could not be written."""

    def action(session):
        row = SearchTrace(interpretation_log_id=interpretation_log_id,
                          trace=limit_size({"schema": SCHEMA_VERSION, **trace}))
        session.add(row)
        session.flush()
        if interpretation_log_id is not None:
            session.execute(update(SearchInterpretationLog)
                            .where(SearchInterpretationLog.id == interpretation_log_id)
                            .values(result_count=len(trace.get("returned") or []),
                                    search_latency_ms=(trace.get("timings_ms") or {}).get("total")))
        return row.id

    return _write("save", action, session_factory)


def set_comment(trace_id: int, comment: str | None, *, session_factory=None) -> bool | None:
    """Store what the user expected. False = no such trace, None = write failed."""

    def action(session):
        row = session.get(SearchTrace, trace_id)
        if row is None:
            return False
        row.comment = (comment or "").strip()[:MAX_COMMENT] or None
        return True

    return _write("comment", action, session_factory)


def append_answer(trace_id: int, answer: dict, *, session_factory=None) -> None:
    """Attach one /search/answer attempt to its trace (the latest MAX_ANSWERS are kept)."""

    def action(session):
        row = session.get(SearchTrace, trace_id, with_for_update=True)
        if row is None:
            return
        value = dict(row.trace)
        value["answers"] = [*value.get("answers", []), answer][-MAX_ANSWERS:]
        row.trace = value

    _write("answer", action, session_factory)


def _document_ids(trace: dict) -> set[int]:
    ids = {item["document_id"] for name in _CANDIDATE_LISTS for item in trace.get(name) or []}
    for answer in trace.get("answers") or []:
        ids.update(answer.get("requested_document_ids") or [])
    return ids


def _redact(trace: dict, hidden: set[int]) -> dict:
    trace = copy.deepcopy(trace)
    for name in _CANDIDATE_LISTS:
        for item in trace.get(name) or []:
            if item["document_id"] in hidden:
                item.pop("title", None)
                item.pop("snippet", None)
                item["redacted"] = True
    for answer in trace.get("answers") or []:
        if hidden.intersection(answer.get("requested_document_ids") or []):
            answer.pop("paragraphs", None)
            answer["sources"] = [{"id": source["id"]} for source in answer.get("sources") or []]
            answer["redacted"] = True
    return trace


def _load(session, trace_id: int) -> dict | None:
    row = session.get(SearchTrace, trace_id)
    if row is None:
        return None
    ids = _document_ids(row.trace)
    visible = set(session.scalars(
        select(Document.id).where(Document.id.in_(ids), Document.is_private.is_not(True))
    )) if ids else set()
    feedback = None
    if row.interpretation_log_id is not None:
        log = session.get(SearchInterpretationLog, row.interpretation_log_id)
        if log is not None and log.feedback_verdict:
            feedback = {"verdict": log.feedback_verdict, "comment": log.feedback_comment,
                        "corrected_query": log.corrected_query}
    return {
        "trace_id": row.id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "user_comment": row.comment,
        "interpretation_log_id": row.interpretation_log_id,
        "interpretation_feedback": feedback,
        **_redact(row.trace, ids - visible),
    }


def get_trace(trace_id: int, *, session_factory=None) -> dict | None:
    """The redacted trace, with the original natural search of a corrected one under ``origin``.

    Read errors propagate: without the privacy lookup nothing may leave.
    """
    session = (session_factory or get_session)()
    try:
        result = _load(session, trace_id)
        if result is None:
            return None
        origin_id = (result.get("request") or {}).get("origin_trace_id")
        if origin_id and origin_id != trace_id:
            result["origin"] = _load(session, origin_id)
        return result
    finally:
        session.close()


def delete_expired_traces(*, session_factory=None) -> int:
    """Retention sweep; database errors propagate to the job."""
    session = (session_factory or get_session)()
    try:
        result = session.execute(delete(SearchTrace).where(SearchTrace.expires_at < func.now()))
        session.commit()
        return result.rowcount or 0
    finally:
        session.close()
