"""Automatic analysis of documents from channels that opted in (``feed_sources.auto_analysis``).

Right after a YouTube document's captions are saved, the worker runs the stages that need no human decision:
historical periods (first, because NER uses them to tell whom a historical text means), NER (entities, places,
persons), dated events and emotional tone. Everything a person must
decide stays manual: transcript spellcheck, chapter division and types, the review queue of persons and places,
promoting events to the world-event registry.

Rules that keep the run safe:

* a stage never overwrites work that already exists (chapters with stored rows, a document with entities), so a
  retry, a second trigger or a backfill cannot undo an operator's edit;
* chapters are numbered like ``/ner/:id`` (preamble = 0) and chapters typed other than TEMAT are skipped, exactly as
  the manual buttons do;
* the model is the household default of the ``chapter_analysis`` task (``chapter_analysis_model``), so switching to
  a local model is one setting; events are extracted WITHOUT the "historical analogies" mode that lets a model
  supply dates from its own knowledge;
* a failure of one chapter or stage is reported in the job result and does not stop the others.
"""

import logging

from sqlalchemy import exists, select

from library.db.models import (
    Document,
    DocumentEntity,
    DocumentEvent,
    DocumentTimePeriod,
    DocumentTone,
    FeedItem,
    FeedSource,
)
from library.feed_source_service import AUTO_ANALYSIS_STAGES
from library.job_queue import enqueue, heartbeat
from library.transcript_chapter_boundaries import parse_sections, resolve_chapter_types

logger = logging.getLogger(__name__)

JOB_TYPE = "channel_auto_analysis"
CHAPTER_STAGES = ("periods", "events", "tones")  # run per chapter, in this order
_STAGE_ROWS = {"periods": DocumentTimePeriod, "events": DocumentEvent, "tones": DocumentTone}
_STAGE_LABELS = {"ner": "Encje (NER)", "periods": "Okresy historyczne", "events": "Wydarzenia", "tones": "Ton"}
BACKFILL_MAX = 20


def channel_auto_stages(session, doc) -> list[str]:
    """Stages enabled by the channel(s) the document came from, in pipeline order."""
    from library.document_countries import channel_feeds

    enabled: set[str] = set()
    for feed in channel_feeds(session, doc):
        enabled.update(feed.auto_analysis or [])
    return [stage for stage in AUTO_ANALYSIS_STAGES if stage in enabled]


def _text_digest(doc: Document) -> str:
    from library.entity_enrichment_service import _text_digest as digest

    return digest(doc)


def enqueue_channel_auto_analysis(session, doc: Document, stages: list[str] | None = None):
    """Queue the run for a document, or return ``None`` when its channel did not opt in.

    Idempotent per document text: the same text is queued once, a changed text queues again.
    """
    stages = channel_auto_stages(session, doc) if stages is None else stages
    if not stages or not (doc.text or doc.text_md or "").strip():
        return None
    digest = _text_digest(doc)
    return enqueue(
        session,
        JOB_TYPE,
        {"document_id": doc.id, "stages": stages, "text_digest": digest},
        idempotency_key=f"{JOB_TYPE}:{doc.id}:{digest}",
    )


def analyzable_chapters(doc: Document) -> list[int]:
    """Editor chapter numbers (preamble = 0, ``##`` chapters 1, 2, …) of the TEMAT chapters with text."""
    text = doc.text or doc.text_md or ""
    types = iter(resolve_chapter_types(text, getattr(doc, "chapter_types", None)))
    number = 0
    positions: list[int] = []
    for section in parse_sections(text):
        if section.heading:
            number += 1
            if next(types, "TEMAT") != "TEMAT":
                continue
        if section.body.strip():
            positions.append(number)
    return positions


def _chapters_with_rows(session, stage: str, document_id: int) -> set[int]:
    model = _STAGE_ROWS[stage]
    return {
        position
        for position in session.scalars(
            select(model.chapter_position).where(model.document_id == document_id).distinct()
        )
        if position is not None
    }


def _run_ner(session, doc: Document, result: dict) -> None:
    from library.document_editing import document_has_embeddings
    from library.entity_enrichment_service import ensure_entity_enrichment_job
    from library.entity_service import refresh_document_entities
    from library.entity_text import document_ner_text

    if session.scalar(select(exists().where(DocumentEntity.document_id == doc.id))):
        result["skipped"]["ner"] = "document already has entities"
        return
    if document_has_embeddings(session, doc.id):
        result["skipped"]["ner"] = "document has embeddings"
        return
    text = document_ner_text(doc)
    if not text.strip():
        result["skipped"]["ner"] = "no NER text"
        return
    rows = refresh_document_entities(session, doc.id, text)
    session.commit()
    result["entities"] = len(rows)
    if rows:  # geocoding, persons and pipelines run in their own job, as after the editor's button
        job = ensure_entity_enrichment_job(session, doc)
        result["enrichment_job"] = job.id


def _run_chapter_stage(session, doc: Document, stage: str, model: str, positions: list[int], result: dict) -> None:
    from library import chapter_analysis_model
    from library.timeline_events import refresh_document_events
    from library.time_periods import refresh_document_periods
    from library.tones import refresh_document_tones

    done = _chapters_with_rows(session, stage, doc.id)
    counters = result["chapters"].setdefault(stage, {"analysed": 0, "skipped_existing": 0, "failed": 0})
    for position in positions:
        if position in done:
            counters["skipped_existing"] += 1
            continue
        try:
            if stage == "periods":
                refresh_document_periods(
                    session, doc, model, chapter_position=position, keep_previous_on_failure=True, editor_numbering=True
                )
            elif stage == "tones":
                refresh_document_tones(
                    session, doc, chapter_analysis_model.default_model(session, "tone"), chapter_position=position, keep_previous_on_failure=True, editor_numbering=True
                )
            else:
                # knowledge=False on purpose: no dates taken from the model's own knowledge, and nothing a
                # local model would not manage.
                refresh_document_events(
                    session, doc, model, chapter_position=position, editor_numbering=True, knowledge=False
                )
            session.commit()
            counters["analysed"] += 1
        except ValueError:
            session.rollback()
            counters["failed"] += 1
            logger.info("auto analysis %s: chapter %s of document %s refused", stage, position, doc.id, exc_info=True)
        except Exception as exc:
            session.rollback()
            counters["failed"] += 1
            result["warnings"].append(f"{stage}, rozdział {position}: {exc}")
            logger.exception("auto analysis %s failed for document %s chapter %s", stage, doc.id, position)


def execute_channel_auto_analysis(session, job) -> dict:
    from library import chapter_analysis_model
    from library.ner_client import NERServiceUnavailable

    document_id = int(job.parameters["document_id"])
    stages = [stage for stage in AUTO_ANALYSIS_STAGES if stage in (job.parameters.get("stages") or [])]
    doc = session.get(Document, document_id)
    if doc is None:
        raise RuntimeError(f"document {document_id} no longer exists")
    result: dict = {"document_id": document_id, "stages": stages, "skipped": {}, "chapters": {}, "warnings": []}
    if not (doc.text or doc.text_md or "").strip():
        result["skipped"]["all"] = "document has no text"
        return result

    chapter_stages = [stage for stage in CHAPTER_STAGES if stage in stages]
    model = positions = None
    if chapter_stages:
        model = chapter_analysis_model.default_model(session)
        positions = analyzable_chapters(doc)
        if model is None:
            result["skipped"]["chapter_stages"] = "no chapter_analysis model available"
        elif not positions:
            result["skipped"]["chapter_stages"] = "no TEMAT chapter with text"
        else:
            result["model"] = model

    def run_chapter_stage(stage: str) -> None:
        heartbeat(session, job.id, {"document_id": document_id, "stage": _STAGE_LABELS[stage]})
        _run_chapter_stage(session, doc, stage, model, positions, result)

    if "model" in result and "periods" in chapter_stages:
        run_chapter_stage("periods")

    ner_unavailable = False
    if "ner" in stages:
        heartbeat(session, job.id, {"document_id": document_id, "stage": _STAGE_LABELS["ner"]})
        try:
            _run_ner(session, doc, result)
        except NERServiceUnavailable:
            session.rollback()
            ner_unavailable = True
            result["warnings"].append("serwis NER niedostępny — job zostanie ponowiony")
        except Exception as exc:
            session.rollback()
            result["warnings"].append(f"ner: {exc}")
            logger.exception("auto analysis NER failed for document %s", document_id)

    if "model" in result:
        for stage in chapter_stages:
            if stage != "periods":
                run_chapter_stage(stage)

    if ner_unavailable:
        # Finished stages are skipped on the retry (their rows exist), so only NER is redone.
        raise RuntimeError("NER service unavailable")
    return result


def feed_documents_to_backfill(session, feed: FeedSource, limit: int) -> list[Document]:
    """Newest documents of a feed that have no entities yet (the sign nothing has analysed them)."""
    return list(
        session.scalars(
            select(Document)
            .join(FeedItem, FeedItem.document_id == Document.id)
            .where(
                FeedItem.feed_source_id == feed.id,
                ~exists().where(DocumentEntity.document_id == Document.id),
            )
            .order_by(Document.id.desc())
            .limit(limit)
        ).unique()
    )


def backfill_feed(session, feed: FeedSource, limit: int = 5, dry_run: bool = False) -> dict:
    """Queue the channel's stages for existing documents, in small batches (call again for the next batch)."""
    stages = [stage for stage in AUTO_ANALYSIS_STAGES if stage in (feed.auto_analysis or [])]
    if not stages:
        raise ValueError("feed has no auto_analysis stages")
    limit = max(1, min(int(limit), BACKFILL_MAX))
    documents = feed_documents_to_backfill(session, feed, limit)
    queued = []
    if not dry_run:
        for doc in documents:
            job = enqueue_channel_auto_analysis(session, doc, stages)
            if job is not None:
                queued.append({"document_id": doc.id, "job_id": job.id})
    return {
        "stages": stages,
        "dry_run": dry_run,
        "candidates": [{"document_id": doc.id, "title": doc.title} for doc in documents],
        "queued": queued,
    }
