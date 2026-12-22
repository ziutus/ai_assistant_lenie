"""REST for the database-backed model allowlist (ADR-032); writes need a service key.

A retired or suspended model (temporary, needs ``suspended_reason``) disappears from every picker (``PATCH {"status": "retired"}``), a new one is offered
after ``POST``; both take effect within the store's cache TTL, without a deploy.
"""

import datetime

from flask import Blueprint, abort, g, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from library import llm_model_store
from library.db.engine import get_scoped_session
from library.db.models import LlmCatalogModel, LlmModel, LlmPricing
from library.llm_model_store import check_model, invalidate_cache

bp = Blueprint("llm_models", __name__)

_PATCHABLE = ("label", "external", "verified", "status", "retires_on", "note", "context_length",
              "max_output_tokens", "suspended_reason", "special_tasks")


def _require_service() -> None:
    if getattr(getattr(g, "auth", None), "kind", None) != "service":
        abort(403, "Zapis listy modeli wymaga klucza service")


def _body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, "Wymagany obiekt JSON")
    return data


def _serialize(model) -> dict:
    return {
        column.name: (value.isoformat() if isinstance(value, (datetime.datetime, datetime.date)) else value)
        for column in LlmModel.__table__.columns
        for value in [getattr(model, column.name)]
    }


def _pricing_warning(session, provider: str, model_id: str) -> str | None:
    """OpenRouter models are priced from its live catalog; every other provider needs an ``llm_pricing`` row."""
    if provider == "openrouter":
        return None
    priced = session.scalars(select(LlmPricing.id).where(
        LlmPricing.provider == provider, LlmPricing.model == model_id, LlmPricing.effective_to.is_(None),
    )).first()
    if priced is None:
        return f"Brak aktywnej ceny w llm_pricing dla {provider}/{model_id}: koszt wywołań będzie nieznany"
    return None


def _error(message: str, status: int):
    return jsonify({"status": "error", "message": message}), status


@bp.get("/llm_models")
def list_models():
    query = select(LlmModel).order_by(LlmModel.id)
    if "status" in request.args:
        if request.args["status"] not in llm_model_store.STATUSES:
            abort(400, f"status musi być jednym z: {', '.join(llm_model_store.STATUSES)}")
        query = query.where(LlmModel.status == request.args["status"])
    models = get_scoped_session().scalars(query).all()
    return jsonify({"status": "success", "models": [_serialize(model) for model in models]})


@bp.post("/llm_models")
def add_model():
    _require_service()
    data = _body()
    values, problem = check_model(
        model_id=data.get("model_id"), label=data.get("label"), provider=data.get("provider"),
        external=data.get("external"), verified=data.get("verified", False),
        status=data.get("status", "active"), retires_on=data.get("retires_on"), note=data.get("note"),
        context_length=data.get("context_length"), max_output_tokens=data.get("max_output_tokens"),
        suspended_reason=data.get("suspended_reason"), special_tasks=data.get("special_tasks", False),
    )
    if problem:
        return _error(problem, 400)
    session = get_scoped_session()
    if session.scalars(select(LlmModel.id).where(LlmModel.model_id == values["model_id"])).first() is not None:
        return _error("Model o tym identyfikatorze już istnieje", 409)
    model = LlmModel(**values)
    model.added_on = datetime.date.today()
    if values["status"] == "retired":
        model.retired_on = datetime.date.today()
    elif values["status"] == "suspended":
        model.suspended_at = datetime.date.today()
    try:
        session.add(model)
        session.commit()
    except IntegrityError:
        session.rollback()
        return _error("Model o tym identyfikatorze już istnieje", 409)
    except Exception:
        session.rollback()
        raise
    invalidate_cache()
    warning = _pricing_warning(session, values["provider"], values["model_id"])
    return jsonify({"status": "success", "model": _serialize(model), "warnings": [warning] if warning else []}), 201


@bp.patch("/llm_models/<int:model_pk>")
def patch_model(model_pk: int):
    _require_service()
    data = _body()
    session = get_scoped_session()
    model = session.get(LlmModel, model_pk)
    if model is None:
        abort(404, "Nie znaleziono modelu")
    for key in ("model_id", "provider"):
        if key in data and data[key] != getattr(model, key):
            return _error(f"{key} jest niezmienny: usuń model i dodaj go ponownie", 400)
    merged = {key: getattr(model, key) for key in ("model_id", "provider", *_PATCHABLE)}
    merged.update({key: data[key] for key in _PATCHABLE if key in data})
    merged["special_tasks"] = data.get("special_tasks", bool(model.special_tasks))
    values, problem = check_model(**merged)
    if problem:
        return _error(problem, 400)
    try:
        if values["status"] != "retired":
            model.retired_on = None
        elif model.status != "retired":
            model.retired_on = datetime.date.today()
        if values["status"] != "suspended":
            model.suspended_at = None
        elif model.status != "suspended":
            model.suspended_at = datetime.date.today()
        for key in _PATCHABLE:
            setattr(model, key, values[key])
        model.updated_at = datetime.datetime.now()
        session.commit()
    except Exception:
        session.rollback()
        raise
    invalidate_cache()
    return jsonify({"status": "success", "model": _serialize(model)})


@bp.delete("/llm_models/<int:model_pk>")
def delete_model(model_pk: int):
    _require_service()
    session = get_scoped_session()
    model = session.get(LlmModel, model_pk)
    if model is None:
        abort(404, "Nie znaleziono modelu")
    try:
        session.delete(model)
        session.commit()
    except Exception:
        session.rollback()
        raise
    invalidate_cache()
    return jsonify({"status": "success", "deleted_model_id": model_pk})


@bp.get("/llm_models/alerts")
def model_alerts():
    from library.llm_catalog_monitor import alerts

    return jsonify({"status": "success", "alerts": alerts(get_scoped_session())})


@bp.post("/llm_models/catalog/check")
def check_model_catalog():
    """Open to household keys: it only refreshes the observed catalog (the button on /llm-models)."""
    from library.llm_catalog_monitor import alerts, check_catalogs

    session = get_scoped_session()
    result = check_catalogs(session)
    return jsonify({"status": "success", "result": result, "alerts": alerts(session)})


@bp.post("/llm_models/alerts/<int:catalog_id>/ack")
def acknowledge_model(catalog_id: int):
    """Open to household keys: hides one "new model" notice."""
    session = get_scoped_session()
    model = session.get(LlmCatalogModel, catalog_id)
    if model is None:
        abort(404, "Nie znaleziono modelu w katalogu")
    try:
        model.acknowledged_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return jsonify({"status": "success"})
