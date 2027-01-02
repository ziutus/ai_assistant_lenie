"""Overview of the on-request text analyses (PR actions and persuasion techniques): done and missing."""

from flask import Blueprint, jsonify, request
from sqlalchemy import func, or_, select

from library.db.engine import get_scoped_session
from library.db.models import (
    Document,
    DocumentPersuasionAnalysis,
    DocumentPersuasionSignal,
    DocumentPrAnalysis,
    DocumentPrSignal,
)
from library.persuasion_analysis import STORED_STATUSES as PERSUASION_STATUSES
from library.persuasion_routes import _cost, _error
from library.pr_analysis import PUBLIC_TYPES, STATUSES

bp = Blueprint("text_analyses", __name__)
# Shorter texts (a bare link, a failed extraction) are not listed as waiting for analysis.
MIN_LISTED_CHARS = 500
ANALYSES = {
    "pr": (DocumentPrAnalysis, DocumentPrSignal),
    "persuasion": (DocumentPersuasionAnalysis, DocumentPersuasionSignal),
}


@bp.get("/text_analyses")
def list_analyses():
    """``view=done``: documents with an analysis; ``view=missing``: without it. ``analysis=any|pr|persuasion``."""
    view, analysis = request.args.get("view", "done"), request.args.get("analysis", "any")
    if view not in ("done", "missing"):
        return _error("Parametr view musi mieć wartość done albo missing.", 400)
    if analysis != "any" and analysis not in ANALYSES:
        return _error("Parametr analysis musi mieć wartość any, pr albo persuasion.", 400)
    try:
        limit = int(request.args.get("limit", 20))
        offset = int(request.args.get("offset", 0))
        if not 1 <= limit <= 100 or not 0 <= offset <= 2**63 - 1:
            raise ValueError
    except ValueError:
        return _error("Limit musi wynosić od 1 do 100, a przesunięcie musi być nieujemną liczbą całkowitą.", 400)
    names = list(ANALYSES) if analysis == "any" else [analysis]
    build = _missing if view == "missing" else _done
    return jsonify(view=view, analysis=analysis, limit=limit, offset=offset,
                   **build(get_scoped_session(), names, limit, offset))


def _public_filters():
    return [Document.document_type.in_(sorted(PUBLIC_TYPES)), Document.is_private.is_(False)]


def _columns():
    return (Document.id.label("document_id"), Document.title, Document.url, Document.document_type)


def _document_fields(row) -> dict:
    return {"document_id": row.document_id, "title": row.title, "url": row.url, "document_type": row.document_type}


def _exists(name: str):
    model = ANALYSES[name][0]
    return select(model.id).where(model.document_id == Document.id).exists()


def _missing(session, names: list[str], limit: int, offset: int) -> dict:
    """Public documents lacking at least one of ``names``."""
    characters = func.length(func.coalesce(func.nullif(Document.text_md, ""), Document.text, ""))
    filters = [*_public_filters(), characters >= MIN_LISTED_CHARS, or_(*(~_exists(name) for name in names))]
    total = session.execute(select(func.count()).select_from(Document).where(*filters)).scalar_one()
    rows = session.execute(
        select(*_columns(), Document.ingested_at, characters.label("characters"),
               *(_exists(name).label(f"has_{name}") for name in ANALYSES))
        .where(*filters).order_by(Document.ingested_at.desc().nulls_last(), Document.id.desc())
        .limit(limit).offset(offset)
    ).all()
    return {"total": total, "documents": [{
        **_document_fields(row), "characters": row.characters,
        "ingested_at": row.ingested_at.isoformat() if row.ingested_at else None,
        **{f"has_{name}": row._mapping[f"has_{name}"] for name in ANALYSES},
    } for row in rows]}


def _done(session, names: list[str], limit: int, offset: int) -> dict:
    """Public documents with at least one of ``names``, newest analysis first, with both analyses of each."""
    filters = [*_public_filters(), or_(*(_exists(name) for name in names))]
    total = session.execute(select(func.count()).select_from(Document).where(*filters)).scalar_one()
    matching = select(Document.id).where(*filters)
    waiting = sum(session.execute(select(func.count()).select_from(signal).where(
        signal.document_id.in_(matching), signal.status == "proposed")).scalar_one()
        for _, signal in (ANALYSES[name] for name in names))
    # PostgreSQL's greatest() skips the missing one.
    newest = [select(func.max(model.created_at)).where(model.document_id == Document.id).scalar_subquery()
              for model, _ in (ANALYSES[name] for name in names)]
    rows = session.execute(
        select(*_columns()).where(*filters).order_by(func.greatest(*newest).desc(), Document.id.desc())
        .limit(limit).offset(offset)
    ).all()
    ids = [row.document_id for row in rows]
    details = {name: _details(session, name, ids) for name in ANALYSES} if ids else {}
    return {"total": total, "waiting_for_review": waiting, "documents": [{
        **_document_fields(row), **{name: details[name].get(row.document_id) for name in ANALYSES},
    } for row in rows]}


def _details(session, name: str, ids: list[int]) -> dict:
    """The latest ``name`` analysis of each document, with the counts of all its current findings."""
    model, signal = ANALYSES[name]
    latest = select(func.max(model.id)).where(model.document_id.in_(ids)).group_by(model.document_id)
    counts = {}
    for document_id, status, count in session.execute(
        select(signal.document_id, signal.status, func.count())
        .where(signal.document_id.in_(ids)).group_by(signal.document_id, signal.status)
    ).all():
        counts[(document_id, status)] = count
    result = {}
    for row in session.scalars(select(model).where(model.id.in_(latest))).all():
        if name == "persuasion":
            usage_log_ids = row.usage_log_ids
        else:
            usage_log_ids = [row.usage_log_id] if row.usage_log_id is not None else []
        result[row.document_id] = {
            "created_at": row.created_at.isoformat(), "model": row.model, "prompt_version": row.prompt_version,
            "cost": _cost(session, usage_log_ids),
            "signals_by_status": {status: counts.get((row.document_id, status), 0) for status in (PERSUASION_STATUSES if name == "persuasion" else STATUSES)},
        }
    return result
