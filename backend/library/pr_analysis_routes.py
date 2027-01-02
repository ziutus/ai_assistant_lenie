"""On-request PR analysis and review of its stored signals."""

import datetime
import json
import logging

from flask import Blueprint, jsonify, request
from sqlalchemy import delete, func, select

from library import ai, app_settings, llm_model_registry, pr_analysis, prompt_templates
from library.db.engine import get_scoped_session
from library.db.models import Document, DocumentPrAnalysis, DocumentPrSignal, LlmUsageLog
from library.entity_text import document_ner_text
from library.llm_usage.context import document_usage_context
from library.persuasion_analysis import clean_text, text_sha256
from library.timeline_events import split_timeline_fragments

logger = logging.getLogger(__name__)
bp = Blueprint("pr_analysis", __name__)
TASK = prompt_templates.TASK_PR_ANALYSIS
SETTING_KEY = "pr_analysis_model"
DEFAULT_MODEL = "openrouter/anthropic/claude-sonnet-5.5"
PRIVATE_MESSAGE = "Analiza działań PR jest dostępna tylko dla publicznych artykułów, linków i filmów."
# An analysis made by an agent on its subscription, not through the paid API.
AGENT_MODEL_PREFIXES = ("claude-code/", "codex/")
MAX_IMPORTED_ITEMS = 200


def _error(message: str, status: int):
    return jsonify({"status": "error", "message": message}), status


def _default_model(saved, models: list[dict]) -> str | None:
    available = [item["id"] for item in models if item["available"]]
    for model in (saved, DEFAULT_MODEL):
        if model in available:
            return model
    return next(iter(available), None)


@bp.get("/pr_analysis/model")
def get_model():
    session = get_scoped_session()
    saved = app_settings.get_setting(session, SETTING_KEY)
    models = llm_model_registry.selectable_models(TASK)
    return jsonify(status="success", default_model=_default_model(saved, models),
                   saved=isinstance(saved, str), models=models)


@bp.put("/pr_analysis/model")
def put_model():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "model" not in body:
        return _error("Podaj pole model.", 400)
    model = body["model"]
    models = llm_model_registry.selectable_models(TASK)
    if model is not None and not any(item["id"] == model and item["available"] for item in models):
        return _error("Ten model jest niedostępny do analizy działań PR.", 400)
    app_settings.set_setting(get_scoped_session(), SETTING_KEY, model)
    return jsonify(status="success", default_model=_default_model(model, models), saved=model is not None)


def _serialize(row) -> dict:
    data = {}
    for column in row.__table__.columns:
        value = getattr(row, column.name)
        data[column.name] = value.isoformat() if isinstance(value, datetime.date) else value
    return data


def _serialize_analysis(session, analysis) -> dict:
    """The analysis row plus what its model call cost, read from the usage log it points at (null when unknown)."""
    usage = session.get(LlmUsageLog, analysis.usage_log_id) if analysis.usage_log_id is not None else None
    return {**_serialize(analysis), "cost": _serialize_cost(usage)}


def _serialize_cost(usage) -> dict | None:
    if usage is None:
        return None
    return {
        "amount": None if usage.cost_amount is None else str(usage.cost_amount),
        "currency": usage.cost_currency, "status": usage.cost_status,
        "prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens,
    }


def _signals(session, doc_id: int):
    return session.scalars(
        select(DocumentPrSignal).where(DocumentPrSignal.document_id == doc_id).order_by(DocumentPrSignal.id),
    ).all()


@bp.get("/document/<int:doc_id>/pr_analysis")
def get_analysis(doc_id: int):
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        return _error("Nie znaleziono dokumentu.", 404)
    size = None
    if pr_analysis.is_public(doc.document_type, doc.is_private):
        template = prompt_templates.get_active(session, TASK, prompt_templates.PR_VARIANT)
        size = pr_analysis.input_size(template.user, title=doc.title or "", text=document_ner_text(doc))
    latest = session.scalar(select(DocumentPrAnalysis).where(
        DocumentPrAnalysis.document_id == doc_id,
    ).order_by(DocumentPrAnalysis.id.desc()).limit(1))
    return jsonify(input=size, latest_analysis=_serialize_analysis(session, latest) if latest is not None else None,
                   signals=[_serialize(row) for row in _signals(session, doc_id)])


@bp.get("/pr_analyses")
def list_analyses():
    kind, status = request.args.get("kind"), request.args.get("status")
    if kind and kind not in pr_analysis.KINDS:
        return _error("Nieprawidłowy rodzaj sygnału.", 400)
    if status and status not in pr_analysis.STATUSES:
        return _error("Nieprawidłowy status sygnału.", 400)
    try:
        limit = int(request.args.get("limit", 20))
        offset = int(request.args.get("offset", 0))
        if not 1 <= limit <= 100 or not 0 <= offset <= 2**63 - 1:
            raise ValueError
    except ValueError:
        return _error("Limit musi wynosić od 1 do 100, a przesunięcie musi być nieujemną liczbą całkowitą.", 400)

    analysis, signal, usage = DocumentPrAnalysis, DocumentPrSignal, LlmUsageLog
    filters = []
    if kind:
        filters.append(signal.kind == kind)
    if status:
        filters.append(signal.status == status)
    counts = (
        select(
            signal.document_id,
            *(func.count().filter(signal.status == value).label(value) for value in pr_analysis.STATUSES),
            *(func.count().filter(signal.kind == value).label(value) for value in pr_analysis.KINDS),
        ).where(*filters).group_by(signal.document_id).cte()
    )
    latest = select(analysis.document_id, func.max(analysis.id).label("analysis_id")).group_by(analysis.document_id)
    # Review decisions can survive reruns, so match against the document's current signals.
    if filters:
        latest = latest.join(counts, counts.c.document_id == analysis.document_id)
    matching = latest.cte()
    session = get_scoped_session()
    total, waiting = session.execute(
        select(func.count(), func.coalesce(func.sum(counts.c.proposed), 0))
        .select_from(matching).outerjoin(counts, counts.c.document_id == matching.c.document_id)
    ).one()
    costs = session.execute(
        select(usage.cost_currency, func.sum(usage.cost_amount))
        .select_from(matching).join(analysis, analysis.document_id == matching.c.document_id)
        .join(usage, usage.id == analysis.usage_log_id)
        .where(usage.cost_currency.is_not(None), usage.cost_amount.is_not(None))
        .group_by(usage.cost_currency).order_by(usage.cost_currency)
    ).all()
    rows = session.execute(
        select(Document.id.label("document_id"), Document.title, Document.url, Document.document_type,
               analysis.created_at, analysis.model, analysis.prompt_version, usage,
               *(counts.c[value] for value in (*pr_analysis.STATUSES, *pr_analysis.KINDS)))
        .select_from(matching).join(analysis, analysis.id == matching.c.analysis_id)
        .join(Document, Document.id == matching.c.document_id).outerjoin(usage, usage.id == analysis.usage_log_id)
        .outerjoin(counts, counts.c.document_id == matching.c.document_id)
        .order_by(analysis.created_at.desc(), analysis.id.desc()).limit(limit).offset(offset)
    ).all()
    return jsonify(
        analyses=[{
            "document_id": row.document_id, "title": row.title, "url": row.url, "document_type": row.document_type,
            "created_at": row.created_at.isoformat(), "model": row.model, "prompt_version": row.prompt_version,
            "cost": _serialize_cost(row.LlmUsageLog),
            "signals_by_status": {value: row._mapping[value] or 0 for value in pr_analysis.STATUSES},
            "signals_by_kind": {value: row._mapping[value] or 0 for value in pr_analysis.KINDS},
        } for row in rows],
        total=total, waiting_for_review=waiting, total_cost={currency: str(amount) for currency, amount in costs},
        limit=limit, offset=offset,
    )


def _store_result(session, doc_id, model, result, usage_log_id, prompt_version):
    analysis = DocumentPrAnalysis(
        document_id=doc_id, model=model, reference_date=result["reference_date"],
        reference_date_source=result["reference_date_field"], text_sha256=result["text_sha256"],
        truncated=result["truncated"], rejected_count=result["rejected"], usage_log_id=usage_log_id,
        prompt_version=prompt_version,
    )
    session.add(analysis)
    session.flush()
    session.execute(delete(DocumentPrSignal).where(
        DocumentPrSignal.document_id == doc_id, DocumentPrSignal.status == "proposed",
    ))
    seen = {(row.kind, row.code, row.quote) for row in _signals(session, doc_id)}
    for fields in pr_analysis.signal_fields(result):
        key = fields["kind"], fields["code"], fields["quote"]
        if key not in seen:
            session.add(DocumentPrSignal(analysis_id=analysis.id, document_id=doc_id, **fields))
            seen.add(key)
    session.flush()
    response = jsonify(latest_analysis=_serialize_analysis(session, analysis), signals=[_serialize(s) for s in _signals(session, doc_id)])
    session.commit()
    return response


def _document_for_analysis(doc, text: str) -> dict:
    return {
        "document_type": doc.document_type, "is_private": doc.is_private, "title": doc.title,
        "text": text, "published_on": doc.published_on, "ingested_at": doc.ingested_at,
    }


def _save(session, doc_id, model, result, usage_log_id, prompt_version):
    try:
        # Serialize replacements and decisions for this document without holding a lock during a model call.
        current = session.get(Document, doc_id, with_for_update=True, populate_existing=True)
        if current is None or not pr_analysis.is_public(current.document_type, current.is_private):
            session.rollback()
            return _error(PRIVATE_MESSAGE, 409)
        return _store_result(session, doc_id, model, result, usage_log_id, prompt_version)
    except Exception:
        session.rollback()
        logger.exception("Saving PR analysis failed for document %s", doc_id)
        return _error("Nie udało się zapisać analizy działań PR.", 500)


@bp.post("/document/<int:doc_id>/pr_analysis")
def run_analysis(doc_id: int):
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        return _error("Nie znaleziono dokumentu.", 404)
    if not pr_analysis.is_public(doc.document_type, doc.is_private):
        return _error(PRIVATE_MESSAGE, 409)

    body = request.get_json(silent=True)
    if body is None and not request.data:
        body = {}
    if not isinstance(body, dict):
        return _error("Podaj dane w formacie obiektu JSON.", 400)
    if "model" in body:
        model = body["model"]
        if not isinstance(model, str) or not llm_model_registry.is_selectable(model, TASK):
            return _error("Ten model jest niedostępny do analizy działań PR.", 400)
    else:
        saved = app_settings.get_setting(session, SETTING_KEY)
        model = _default_model(saved, llm_model_registry.selectable_models(TASK))
        if model is None:
            return _error("Brak dostępnego modelu do analizy działań PR.", 503)

    text = document_ner_text(doc)
    if not text[:pr_analysis.MAX_TEXT_CHARS].strip():
        return _error("Dokument nie ma tekstu do analizy.", 409)
    document = _document_for_analysis(doc, text)
    template = prompt_templates.get_active(session, TASK, prompt_templates.PR_VARIANT)
    session.rollback()  # Release the read transaction before calling external services.
    usage_log_id = None

    def ask(prompt, selected_model):
        nonlocal usage_log_id
        with document_usage_context(doc_id):
            response = ai.ai_ask(prompt, selected_model, temperature=0.1, max_token_count=pr_analysis.MAX_OUTPUT_TOKENS,
                                 operation=TASK, response_format=pr_analysis.RESPONSE_FORMAT,
                                 prompt_version=template.label)
        usage_log_id = getattr(response.usage, "usage_log_id", None)
        return response.response_text

    try:
        result = pr_analysis.analyze(document, model, ask, template=template)
    except (Exception, SystemExit):
        logger.exception("PR analysis failed for document %s", doc_id)
        return _error("Model nie zwrócił wyniku, który można odczytać.", 502)

    return _save(session, doc_id, model, result, usage_log_id, template.label)


def _agent_document(session, doc_id: int):
    """``(document, text, None)`` for a public document with text, or ``(None, None, error response)``."""
    doc = session.get(Document, doc_id)
    if doc is None:
        return None, None, _error("Nie znaleziono dokumentu.", 404)
    if not pr_analysis.is_public(doc.document_type, doc.is_private):
        return None, None, _error(PRIVATE_MESSAGE, 409)
    text = document_ner_text(doc)
    if not text.strip():
        return None, None, _error("Dokument nie ma tekstu do analizy.", 409)
    return doc, text, None


@bp.get("/document/<int:doc_id>/pr_analysis/prompt")
def get_prompts(doc_id: int):
    """The active prompt over the whole text, in fragments, for an agent that analyses on its subscription."""
    session = get_scoped_session()
    doc, text, error = _agent_document(session, doc_id)
    if error:
        return error
    template = prompt_templates.get_active(session, TASK, prompt_templates.PR_VARIANT)
    prompts = [pr_analysis.render_prompt(template.user, title=doc.title or "", text=fragment)
               for fragment in split_timeline_fragments(clean_text(text), pr_analysis.MAX_TEXT_CHARS)]
    return jsonify(prompt_version=template.label, text_sha256=text_sha256(text), prompts=prompts,
                   schema=pr_analysis.SCHEMA)


@bp.post("/document/<int:doc_id>/pr_analysis/import")
def import_analysis(doc_id: int):
    """Store what an agent found with the prompts of ``/prompt``; grounded and checked like a model's answer."""
    session = get_scoped_session()
    doc, text, error = _agent_document(session, doc_id)
    if error:
        return error
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _error("Podaj dane w formacie obiektu JSON.", 400)
    model, version = body.get("model"), body.get("prompt_version")
    if not (isinstance(model, str) and model.startswith(AGENT_MODEL_PREFIXES) and len(model) <= 120):
        return _error("Pole model musi zaczynać się od claude-code/ albo codex/.", 400)
    if not prompt_templates.is_prompt_label(prompt_templates.PR_VARIANT, version):
        return _error("Podaj prompt_version zwrócone przez /pr_analysis/prompt.", 400)
    answer = {key: body.get(key) for key in ("conflicts", "techniques")}
    if not all(isinstance(items, list) and len(items) <= MAX_IMPORTED_ITEMS for items in answer.values()):
        return _error(f"Pola conflicts i techniques muszą być listami do {MAX_IMPORTED_ITEMS} pozycji.", 400)
    if body.get("text_sha256") != text_sha256(text):
        return _error("Tekst dokumentu zmienił się od pobrania promptu. Pobierz go i przeanalizuj ponownie.", 409)
    document = _document_for_analysis(doc, text)
    template = prompt_templates.ResolvedTemplate(None, version, None, "")
    session.rollback()  # The death-date check calls Wikidata.
    try:
        result = pr_analysis.analyze(document, model, lambda *_: json.dumps(answer), template=template,
                                     max_chars=None)
    except Exception:
        logger.exception("Reading imported PR analysis failed for document %s", doc_id)
        return _error("Nie udało się odczytać wyników analizy.", 400)
    return _save(session, doc_id, model, result, None, version)


@bp.patch("/pr_signals/<int:signal_id>")
def review_signal(signal_id: int):
    body = request.get_json(silent=True)
    status = body.get("status") if isinstance(body, dict) else None
    if status not in pr_analysis.STATUSES:
        return _error("Nieprawidłowy status sygnału.", 400)

    session = get_scoped_session()
    doc_id = session.scalar(select(DocumentPrSignal.document_id).where(DocumentPrSignal.id == signal_id))
    if doc_id is None or session.get(Document, doc_id, with_for_update=True) is None:
        return _error("Nie znaleziono sygnału.", 404)
    row = session.get(DocumentPrSignal, signal_id)
    if row is None:
        return _error("Nie znaleziono sygnału.", 404)
    try:
        row.status = status
        response = jsonify(status="success", signal=_serialize(row))
        session.commit()
        return response
    except Exception:
        session.rollback()
        logger.exception("Saving PR signal decision failed for signal %s", signal_id)
        return _error("Nie udało się zapisać decyzji.", 500)
