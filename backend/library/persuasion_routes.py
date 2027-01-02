"""On-request analysis of persuasion techniques in a public document, and review of its findings."""

import logging

from flask import Blueprint, jsonify, request
from sqlalchemy import delete, select

from library import ai, app_settings, llm_model_registry, persuasion_analysis, prompt_templates
from library.db.engine import get_scoped_session
from library.db.models import Document, DocumentPersuasionAnalysis, DocumentPersuasionSignal, LlmUsageLog
from library.entity_text import document_ner_text
from library.llm_parallel import map_llm_calls
from library.llm_usage.context import document_usage_context
from library.pr_analysis import is_public

logger = logging.getLogger(__name__)
bp = Blueprint("persuasion_analysis", __name__)
TASK = prompt_templates.TASK_PERSUASION
SETTING_KEY = "persuasion_analysis_model"
DEFAULT_MODEL = "openrouter/anthropic/claude-sonnet-5.5"
# An analysis made by an agent on its subscription, not through the paid API.
AGENT_MODEL_PREFIXES = ("claude-code/", "codex/")
MAX_IMPORTED_FINDINGS = 500
PRIVATE_MESSAGE = "Analiza technik perswazji jest dostępna tylko dla publicznych artykułów, linków i filmów."


def _error(message: str, status: int):
    return jsonify({"status": "error", "message": message}), status


def _default_model(saved, models: list[dict]) -> str | None:
    available = [item["id"] for item in models if item["available"]]
    return next((model for model in (saved, DEFAULT_MODEL) if model in available), next(iter(available), None))


@bp.get("/persuasion_analysis/model")
def get_model():
    saved = app_settings.get_setting(get_scoped_session(), SETTING_KEY)
    models = llm_model_registry.selectable_models(TASK)
    return jsonify(status="success", default_model=_default_model(saved, models),
                   saved=isinstance(saved, str), models=models)


@bp.put("/persuasion_analysis/model")
def put_model():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "model" not in body:
        return _error("Podaj pole model.", 400)
    model = body["model"]
    models = llm_model_registry.selectable_models(TASK)
    if model is not None and not any(item["id"] == model and item["available"] for item in models):
        return _error("Ten model jest niedostępny do analizy technik perswazji.", 400)
    app_settings.set_setting(get_scoped_session(), SETTING_KEY, model)
    return jsonify(status="success", default_model=_default_model(model, models), saved=model is not None)


def _public_document(session, doc_id: int, **options):
    """``(document, None)`` or ``(None, error response)``."""
    doc = session.get(Document, doc_id, **options)
    if doc is None:
        return None, _error("Nie znaleziono dokumentu.", 404)
    if not is_public(doc.document_type, doc.is_private):
        return None, _error(PRIVATE_MESSAGE, 409)
    return doc, None


def _serialize(row) -> dict:
    data = {}
    for column in row.__table__.columns:
        value = getattr(row, column.name)
        data[column.name] = value.isoformat() if hasattr(value, "isoformat") else value
    return data


def _cost(session, usage_log_ids: list) -> dict | None:
    """Summed cost of the run's calls; ``amount`` is null when any call has no known price."""
    logs = [log for log in (session.get(LlmUsageLog, i) for i in usage_log_ids) if log is not None]
    if not logs:
        return None
    currencies = {log.cost_currency for log in logs}
    known = len(logs) == len(usage_log_ids) and len(currencies) == 1 and all(log.cost_amount is not None for log in logs)
    statuses = {log.cost_status for log in logs}
    return {
        "amount": str(sum(log.cost_amount for log in logs)) if known else None,
        "currency": currencies.pop() if known else None,
        "status": "estimated" if "estimated" in statuses else statuses.pop(),
        "prompt_tokens": sum(log.prompt_tokens or 0 for log in logs),
        "completion_tokens": sum(log.completion_tokens or 0 for log in logs),
    }


def _signals(session, doc_id: int):
    return session.scalars(select(DocumentPersuasionSignal).where(
        DocumentPersuasionSignal.document_id == doc_id).order_by(DocumentPersuasionSignal.id)).all()


def _result(session, doc_id: int, analysis, **extra):
    latest = None
    if analysis is not None:
        latest = {**_serialize(analysis), "cost": _cost(session, analysis.usage_log_ids)}
    return jsonify(latest_analysis=latest, signals=[_serialize(row) for row in _signals(session, doc_id)], **extra)


@bp.get("/document/<int:doc_id>/persuasion_analysis")
def get_analysis(doc_id: int):
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        return _error("Nie znaleziono dokumentu.", 404)
    size = None
    if is_public(doc.document_type, doc.is_private):
        template = prompt_templates.get_active(session, TASK, TASK)
        size = persuasion_analysis.input_size(template.user, title=doc.title or "", text=document_ner_text(doc))
    latest = session.scalar(select(DocumentPersuasionAnalysis).where(
        DocumentPersuasionAnalysis.document_id == doc_id,
    ).order_by(DocumentPersuasionAnalysis.id.desc()).limit(1))
    return _result(session, doc_id, latest, input=size)


@bp.get("/document/<int:doc_id>/persuasion_analysis/prompt")
def get_prompts(doc_id: int):
    """The rendered prompts of the active template, for an agent that analyses on its own subscription."""
    session = get_scoped_session()
    doc, error = _public_document(session, doc_id)
    if error:
        return error
    text = document_ner_text(doc)
    template = prompt_templates.get_active(session, TASK, TASK)
    prompts = persuasion_analysis.render_prompts(template.user, title=doc.title or "", text=text)
    if not prompts:
        return _error("Dokument nie ma tekstu do analizy.", 409)
    return jsonify(prompt_version=template.label, text_sha256=persuasion_analysis.text_sha256(text),
                   prompts=prompts, schema=persuasion_analysis.SCHEMA)


def _store(session, doc_id, model, findings, rejected, *, text, fragments, prompt_version, usage_log_ids):
    analysis = DocumentPersuasionAnalysis(
        document_id=doc_id, model=model, prompt_version=prompt_version, fragments=fragments,
        text_sha256=persuasion_analysis.text_sha256(text), rejected_count=rejected, usage_log_ids=usage_log_ids,
    )
    session.add(analysis)
    session.flush()
    # Reviewer decisions survive a new run; only open proposals and borderline cases are replaced.
    session.execute(delete(DocumentPersuasionSignal).where(
        DocumentPersuasionSignal.document_id == doc_id, DocumentPersuasionSignal.status.in_(persuasion_analysis.OPEN_STATUSES)))
    settled = {(row.code, row.quote) for row in _signals(session, doc_id)}
    for finding in findings:
        if (finding["code"], finding["quote"]) in settled:
            continue
        details = {key: finding[key] for key in ("who", "thesis", "explanation", "support", "support_quote")}
        if finding["borderline"]:
            details["doubt"] = finding["doubt"]  # stays after the reviewer's decision
        session.add(DocumentPersuasionSignal(
            status="borderline" if finding["borderline"] else "proposed",
            analysis_id=analysis.id, document_id=doc_id, code=finding["code"], quote=finding["quote"],
            signal_phrase=finding["signal_phrase"],
            details=details,
        ))
    session.flush()
    response = _result(session, doc_id, analysis)
    session.commit()
    return response


def _save(session, doc_id, *args, **kwargs):
    try:
        # Serialize replacements for this document without holding a lock during a model call.
        _, error = _public_document(session, doc_id, with_for_update=True, populate_existing=True)
        if error:
            session.rollback()
            return error
        return _store(session, doc_id, *args, **kwargs)
    except Exception:
        session.rollback()
        logger.exception("Saving persuasion analysis failed for document %s", doc_id)
        return _error("Nie udało się zapisać analizy technik perswazji.", 500)


@bp.post("/document/<int:doc_id>/persuasion_analysis")
def run_analysis(doc_id: int):
    session = get_scoped_session()
    doc, error = _public_document(session, doc_id)
    if error:
        return error
    body = request.get_json(silent=True)
    if body is None and not request.data:
        body = {}
    if not isinstance(body, dict):
        return _error("Podaj dane w formacie obiektu JSON.", 400)
    if "model" in body:
        model = body["model"]
        if not isinstance(model, str) or not llm_model_registry.is_selectable(model, TASK):
            return _error("Ten model jest niedostępny do analizy technik perswazji.", 400)
    else:
        model = _default_model(app_settings.get_setting(session, SETTING_KEY),
                               llm_model_registry.selectable_models(TASK))
        if model is None:
            return _error("Brak dostępnego modelu do analizy technik perswazji.", 503)

    text = document_ner_text(doc)
    template = prompt_templates.get_active(session, TASK, TASK)
    prompts = persuasion_analysis.render_prompts(template.user, title=doc.title or "", text=text)
    if not prompts:
        return _error("Dokument nie ma tekstu do analizy.", 409)
    session.rollback()  # Release the read transaction before calling external services.

    def ask(prompt):
        response = ai.ai_ask(prompt, model, temperature=0.1,
                             max_token_count=persuasion_analysis.MAX_OUTPUT_TOKENS, operation=TASK,
                             response_format=persuasion_analysis.RESPONSE_FORMAT, prompt_version=template.label)
        findings = persuasion_analysis.parse_answer(response.response_text)
        return persuasion_analysis.limit_fragment(findings), getattr(response.usage, "usage_log_id", None)

    try:
        with document_usage_context(doc_id):
            answers = map_llm_calls(ask, prompts)
    except (Exception, SystemExit):
        logger.exception("Persuasion analysis failed for document %s", doc_id)
        return _error("Model nie zwrócił wyniku, który można odczytać.", 502)
    findings, rejected = persuasion_analysis.ground([f for found, _ in answers for f in found], text)
    return _save(session, doc_id, model, findings, rejected, text=text, fragments=len(prompts),
                 prompt_version=template.label, usage_log_ids=[i for _, i in answers if i is not None])


@bp.post("/document/<int:doc_id>/persuasion_analysis/import")
def import_analysis(doc_id: int):
    """Store findings an agent made from the prompts of ``/prompt``; they are grounded like a model's answer."""
    session = get_scoped_session()
    doc, error = _public_document(session, doc_id)
    if error:
        return error
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _error("Podaj dane w formacie obiektu JSON.", 400)
    model, version, findings = body.get("model"), body.get("prompt_version"), body.get("findings")
    if not (isinstance(model, str) and model.startswith(AGENT_MODEL_PREFIXES) and len(model) <= 120):
        return _error("Pole model musi zaczynać się od claude-code/ albo codex/.", 400)
    if not prompt_templates.is_prompt_label(TASK, version):
        return _error("Podaj prompt_version zwrócone przez /persuasion_analysis/prompt.", 400)
    if not isinstance(findings, list) or len(findings) > MAX_IMPORTED_FINDINGS:
        return _error(f"Pole findings musi być listą do {MAX_IMPORTED_FINDINGS} pozycji.", 400)
    text = document_ner_text(doc)
    if body.get("text_sha256") != persuasion_analysis.text_sha256(text):
        return _error("Tekst dokumentu zmienił się od pobrania promptu. Pobierz go i przeanalizuj ponownie.", 409)
    fragments = len(persuasion_analysis.render_prompts("{{ text }}", title="", text=text))
    kept, rejected = persuasion_analysis.ground(findings, text)
    session.rollback()
    return _save(session, doc_id, model, kept, rejected, text=text, fragments=fragments,
                 prompt_version=version, usage_log_ids=[])


@bp.patch("/persuasion_signals/<int:signal_id>")
def review_signal(signal_id: int):
    body = request.get_json(silent=True)
    status = body.get("status") if isinstance(body, dict) else None
    if status not in persuasion_analysis.STATUSES:
        return _error("Nieprawidłowy status sygnału.", 400)
    session = get_scoped_session()
    row = session.get(DocumentPersuasionSignal, signal_id, with_for_update=True)
    if row is None:
        return _error("Nie znaleziono sygnału.", 404)
    try:
        row.status = status
        response = jsonify(status="success", signal=_serialize(row))
        session.commit()
        return response
    except Exception:
        session.rollback()
        logger.exception("Saving persuasion signal decision failed for signal %s", signal_id)
        return _error("Nie udało się zapisać decyzji.", 500)

