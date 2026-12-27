"""Resume the missing analyses shown on the NER page using the durable job queue."""

import hashlib
import json
import logging

from openai import APIConnectionError, APITimeoutError
from sqlalchemy import func, select

from library import chapter_analysis_model, geopolitics_detect, office_mentions_service, time_periods, timeline_events, tones
from library.analysis_progress import analysis_progress, finish_plan, record_combined_checks, record_offices_check
from library.db.models import Document, Job, LlmUsageLog
from library.geopolitics_service import GeopoliticsError
from library.job_queue import heartbeat
from library.llm_usage.context import queue_job_usage

logger = logging.getLogger(__name__)
JOB_TYPE = "finish_chapter_analysis"
ACTIVE = ("queued", "running", "cancel_requested")


def input_digest(doc: Document) -> str:
    payload = json.dumps([doc.text or doc.text_md, doc.chapter_types], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def current_plan(session, doc: Document) -> list[dict]:
    return finish_plan(analysis_progress(session, doc))


def latest_job(session, doc_id: int, *, active_only: bool = False) -> Job | None:
    query = select(Job).where(Job.type == JOB_TYPE, Job.parameters["document_id"].as_string() == str(doc_id))
    if active_only:
        query = query.where(Job.status.in_(ACTIVE))
    return session.scalar(query.order_by(Job.created_at.desc(), Job.id.desc()).limit(1))


def job_cost(session, job_id: str) -> dict:
    groups = session.execute(
        select(LlmUsageLog.cost_currency, func.sum(LlmUsageLog.cost_amount),
               func.count() - func.count(LlmUsageLog.cost_amount))
        .where(LlmUsageLog.queue_job_id == job_id)
        .group_by(LlmUsageLog.cost_currency)
        .order_by(LlmUsageLog.cost_currency)
    )
    amounts = []
    unknown = 0
    for currency, amount, missing in groups:
        unknown += missing
        if currency and amount is not None:
            amounts.append({"amount": str(amount), "currency": currency})
    return {"amounts": amounts, "unknown_calls": unknown}


class IncompleteAnalysis(ValueError):
    """The provider answered, but the result did not pass the analysis checks."""


def _analyse(session, doc, stage, position, user_id) -> list[str]:
    if stage == "offices":
        return office_mentions_service.detect(session, doc, position)
    if stage == "geopolitics":
        geopolitics_detect.detect_for_document(session, doc.id, position=position, user_id=user_id)
        return []

    model = chapter_analysis_model.default_model(session, "tone" if stage == "tones" else None)
    if not model:
        raise IncompleteAnalysis("Brak dostępnego modelu analiz rozdziałów.")
    if stage == "events":
        result = timeline_events.refresh_document_events(
            session, doc, model, chapter_position=position, editor_numbering=True, knowledge=False,
        )
        if not timeline_events.events_run_succeeded(result):
            raise IncompleteAnalysis("Odpowiedź modelu była nieczytelna lub propozycje nie przeszły walidacji.")
    else:
        refresh = tones.refresh_document_tones if stage == "tones" else time_periods.refresh_document_periods
        result = refresh(
            session, doc, model, chapter_position=position, editor_numbering=True, keep_previous_on_failure=True,
        )
        if result.get("kept_previous") or any(report.get("invalid_json") for report in result.get("chapters", [])):
            raise IncompleteAnalysis("Odpowiedź modelu była nieczytelna.")
    return []


def _step(session, doc, job, stage, position):
    try:
        with session.begin_nested():
            warnings = _analyse(session, doc, stage, position, job.initiated_by_user_id)
            session.refresh(doc, ["text", "text_md", "chapter_types", "analysis_progress_marks"],
                            with_for_update={"key_share": True})
            if input_digest(doc) != job.parameters["input_digest"]:
                raise IncompleteAnalysis("Treść lub typy rozdziałów zmieniły się podczas analizy.")
            if stage == "offices":
                record_offices_check(doc, position)
            else:
                record_combined_checks(doc, position, {stage: True})
    except IncompleteAnalysis as exc:
        return {"status": "failed", "error": str(exc)}
    except (APIConnectionError, APITimeoutError):
        return {"status": "failed", "error": "Dostawca modelu nie odpowiedział."}
    except GeopoliticsError as exc:
        return {"status": "failed", "error": str(exc)}
    except Exception:
        logger.exception("Chapter analysis job %s failed at %s/%s", job.id, stage, position)
        return {"status": "failed", "error": "Analiza rozdziału zakończyła się błędem. Szczegóły w logach workera."}
    return {"status": "succeeded", "warnings": warnings}


def execute_finish_chapter_analysis(session, job: Job) -> dict:
    doc_id = job.parameters["document_id"]
    steps = [
        {"analysis": item["analysis"], "label": item["label"], "chapter": position}
        for item in job.parameters["plan"]
        for position in item["chapters"]
    ]
    saved = job.progress or {}
    outcomes = list(saved.get("outcomes", []))
    if saved.get("current"):
        # A request interrupted by a restart may already have incurred a charge.
        outcomes.append({**saved["current"], "status": "failed", "error": "Worker został przerwany w trakcie analizy."})
    doc = session.get(Document, doc_id)
    pending = {
        (item["analysis"], position)
        for item in current_plan(session, doc)
        for position in item["chapters"]
    } if doc is not None else set()
    progress = {"total": len(steps), "outcomes": outcomes, "current": None}
    with queue_job_usage(job.id):
        for step in steps[len(outcomes):]:
            heartbeat(session, job.id, {**progress, "current": step})
            # Keep stale-job recovery from requeuing a live model call. NO KEY UPDATE
            # permits the recorder's independent transaction to reference this job.
            session.execute(select(Job.id).where(Job.id == job.id).with_for_update(key_share=True)).scalar_one()
            doc = session.get(Document, doc_id, populate_existing=True)
            stage, position = step["analysis"], step["chapter"]
            if doc is None or input_digest(doc) != job.parameters["input_digest"]:
                outcome = {"status": "failed", "error": "Dokument usunięto albo zmieniły się treść lub typy rozdziałów."}
            elif (stage, position) not in pending:
                outcome = {"status": "skipped", "reason": "Rozdział jest już przeanalizowany."}
            else:
                outcome = _step(session, doc, job, stage, position)
            outcomes = [*outcomes, {**step, **outcome}]
            progress = {"total": len(steps), "outcomes": outcomes, "current": None}
            # Save the result and checkpoint in the same commit, including successful empty results.
            heartbeat(session, job.id, progress)
    return {"document_id": doc_id, **progress, "cost": job_cost(session, job.id)}
