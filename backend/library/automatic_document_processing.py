"""Eligibility, review and durable checkpoints for automatic chunk processing."""

import json
from collections import Counter
from hashlib import sha256

from sqlalchemy import or_, select

from library.db.models import (
    Document, DocumentAnalysisJob, DocumentAnalysisRun, DocumentChunk, DocumentRemovedLine,
    DocumentTopicSection, Job,
)
from library.document_editing import document_has_embeddings

MODES = {"webpage": "article", "youtube": "transcript"}
MAX_NOISE_PERCENT = 30
ACTIVE = ("queued", "running")


def active_analysis_job(session, document_id):
    return session.scalars(
        select(DocumentAnalysisJob).where(
            DocumentAnalysisJob.document_id == document_id, DocumentAnalysisJob.status.in_(ACTIVE),
        ).order_by(DocumentAnalysisJob.created_at.desc()).limit(1)
    ).first()


def processing_blocks(session, doc, *, own_job_id=None, indexing_active=False):
    from library.document_analysis_service import _extract_text

    reasons = []
    mode = MODES.get(doc.document_type)
    if not mode:
        reasons.append("Automatyczne przetwarzanie obsługuje artykuły i filmy YouTube.")
    else:
        text, field = _extract_text(doc, prefer_md=mode == "article")
        # Captions use JSON segments; AssemblyAI also stores plain raw text.
        bad_raw = field == "text_raw" and text.lstrip().startswith(("[", "{", "<"))
        if not text.strip() or (mode == "transcript" and bad_raw):
            reasons.append("Brak transkrypcji YouTube." if mode == "transcript" else "Brak tekstu artykułu do analizy.")

    if document_has_embeddings(session, doc.id):
        reasons.append("Dokument ma już embeddingi.")
    active = active_analysis_job(session, doc.id)
    generic_job = session.scalar(select(Job.id).where(
        Job.parameters["document_id"].as_string() == str(doc.id),
        Job.status.in_((*ACTIVE, "cancel_requested")),
    ).limit(1))
    if indexing_active or (active is not None and active.id != own_job_id) or generic_job is not None:
        reasons.append("Dokument ma aktywne zadanie.")

    runs = select(DocumentAnalysisRun.id).where(
        DocumentAnalysisRun.document_id == doc.id, DocumentAnalysisRun.status != "superseded",
    )
    reviewed = session.scalar(runs.where(DocumentAnalysisRun.status == "reviewed").limit(1))
    edited = session.scalar(select(DocumentChunk.id).where(
        DocumentChunk.run_id.in_(runs),
        or_(
            DocumentChunk.updated_at != DocumentChunk.created_at,
            DocumentChunk.status.in_(("split_requested", "split", "skipped")),
            # The transcript splitter can preapprove source chapter types.
            (DocumentChunk.status == "approved") & (DocumentChunk.type == "TEMAT"),
        ),
    ).limit(1))
    removed_lines = session.scalar(select(DocumentRemovedLine.id).where(
        DocumentRemovedLine.run_id.in_(runs),
    ).limit(1))
    edited_section = session.scalar(select(DocumentTopicSection.id).where(
        DocumentTopicSection.run_id.in_(runs),
        DocumentTopicSection.updated_at != DocumentTopicSection.created_at,
    ).limit(1))
    if any(value is not None for value in (reviewed, edited, removed_lines, edited_section)):
        reasons.append("Dokument ma przebieg z ręcznym przeglądem lub poprawkami.")
    return reasons


def source_digest(doc):
    source = (
        doc.text, doc.text_md, doc.text_raw, doc.chapter_list, doc.chapter_types, doc.outline_anchors, doc.outline_md,
    )
    return sha256(json.dumps(source, sort_keys=True).encode("utf-8")).hexdigest()


def _lock_unchanged_document(session, job):
    doc = session.get(Document, job.document_id, with_for_update={"key_share": True}, populate_existing=True)
    if source_digest(doc) != job.parameters["source_digest"]:
        raise ValueError("Tekst lub rozdziały zmieniły się podczas przetwarzania.")


def _lock_review_chunks(session, run):
    session.refresh(run)
    chunks = session.scalars(
        select(DocumentChunk).where(DocumentChunk.run_id == run.id)
        .order_by(DocumentChunk.position).with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).all()
    if any(chunk.updated_at != chunk.created_at for chunk in chunks):
        raise ValueError("Fragmenty zostały zmienione podczas automatycznego przetwarzania.")
    return chunks


def review_report(chunks):
    failed = [chunk.position for chunk in chunks if chunk.status == "needs_reanalysis"]
    total = sum(len(chunk.original_text) for chunk in chunks)
    noise = sum(len(chunk.original_text) for chunk in chunks if chunk.type in ("REKLAMA", "SZUM"))
    reasons = []
    if failed:
        reasons.append("Analiza nie powiodła się dla fragmentów: " + ", ".join(map(str, failed)) + ".")
    if noise * 100 > total * MAX_NOISE_PERCENT:
        reasons.append(f"Reklamy i szum przekraczają {MAX_NOISE_PERCENT}% znaków.")
    if not any(chunk.type == "TEMAT" for chunk in chunks):
        reasons.append("Brak fragmentów typu TEMAT.")
    return {
        "status": "needs_review" if reasons else "reviewed",
        "reasons": reasons,
        "approved": 0,
        "skipped_by_type": {},
        "noise_percent": round(100 * noise / total, 2) if total else 0,
    }


def approve_and_close_review(run, approved, skipped=()):
    for chunk in approved:
        chunk.status = "approved"
    for chunk in skipped:
        chunk.status = "skipped"
    run.status = "reviewed"


def complete_automatic_run(session, run, job_id, progress):
    from library.document_analysis_service import generate_embeddings_from_run

    # Commit review and its result together. Restart can then go directly to
    # indexing, without re-running paid chunk analysis or changing decisions.
    job = session.get(DocumentAnalysisJob, job_id)
    report = (job.parameters or {}).get("result")
    if report is None:
        _lock_unchanged_document(session, job)
        chunks = _lock_review_chunks(session, run)
        report = review_report(chunks)
        if report["status"] == "reviewed":
            approved = [chunk for chunk in chunks if chunk.type == "TEMAT"]
            skipped = [chunk for chunk in chunks if chunk.type != "TEMAT"]
            approve_and_close_review(run, approved, skipped)
            report["approved"] = len(approved)
            report["skipped_by_type"] = dict(Counter(chunk.type for chunk in skipped))
        else:
            run.status = "in_review"
        job.parameters = {**job.parameters, "result": report}
        session.commit()

    if report["status"] == "needs_review":
        return "Przetwarzanie zatrzymane do ręcznego przeglądu."
    if "embeddings" not in report:
        _lock_unchanged_document(session, job)
        chunks = _lock_review_chunks(session, run)
        approved_count = sum(chunk.type == "TEMAT" and chunk.status == "approved" for chunk in chunks)
        if run.status != "reviewed" or approved_count != report["approved"]:
            raise ValueError("Wynik przeglądu zmienił się przed indeksowaniem.")
        progress("Zatwierdzono fragmenty. Rozpoczynam generowanie embeddingów.")

        def save_embeddings(result):
            job.parameters = {**job.parameters, "result": {**report, "status": "done", "embeddings": result}}

        generate_embeddings_from_run(session, run.id, progress_fn=progress, checkpoint=save_embeddings)
    return "Automatyczne przetwarzanie zakończone."
