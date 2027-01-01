"""Flask blueprint: chunk review API.

The interactive review UI lives in the React frontend (`/chunks/:id` in
web_interface_react) — the legacy standalone HTML page previously served at
GET /chunk_review was removed 2026-07-08 (Etap 6): it predated modes/sections/
embeddings/notes and only ever supported the YouTube/transcript case.

Endpoints:
  GET  /analysis_runs?doc_id=<id>            — list runs for a document
  GET  /document/<doc_id>/chapters           — table of contents (H1/H2 headers, or TEMAT chunk topics as fallback)
  GET  /document/<doc_id>/chapter/<position> — one chapter's text (reader view)
  POST /document/<doc_id>/analyze_chunks     — create a new analysis run
  POST /document/<doc_id>/process_automatically — preview or queue analysis, review and indexing
  GET  /analysis_run/<run_id>/chunks         — run data (chunks + segments;
                                               lite/section_id/positions/offset/limit for books)
  POST /analysis_run/<run_id>/extract_speakers
  POST /analysis_run/<run_id>/set_monologue_speaker — sole speaker = author (byline), no LLM
  POST /analysis_run/<run_id>/extract_author
  PATCH /analysis_run/<run_id>               — run workflow status
  PATCH /topic_section/<section_id>          — edit section title
  PATCH /chunk/<chunk_id>                    — update status / type / topic / split_at_seg
  POST /document/<doc_id>/obsidian_notes     — record vault note paths on the document (+ chunks of a run)
  POST /chunk/<chunk_id>/execute_split
  POST /chunk/<chunk_id>/merge_with_next
  POST /chunk/<chunk_id>/remove_span         — cut one exact substring out of original_text
  POST /chunk/<chunk_id>/reanalyze
"""

import bisect
import json
import logging
import re
import threading
import time
import uuid
from calendar import monthrange
from collections import Counter
from datetime import date, datetime

from flask import Blueprint, jsonify, request, abort
from sqlalchemy import func, or_, select, text as sa_text, update as sa_update
from sqlalchemy.exc import InvalidRequestError

from library import automatic_document_processing as automatic
from library import deploy_slot
from library.analysis_progress import clear_combined_retry, record_combined_checks
from library.db.engine import get_scoped_session
from library.db.models import (
    CitedPublication, DocumentAnalysisJob, DocumentAnalysisRun, DocumentChunk, DocumentCitedPublication,
    DocumentRemovedLine, DocumentTopicSection,
    Document, DocumentEmbedding,
)
from library.default_models import DEFAULT_LLM_MODEL
from library.embedding_chunking import active_index_version
from library.raw_html import source_html
from library.document_prompt_provenance import set_output_version, set_speaker_version

logger = logging.getLogger(__name__)

bp = Blueprint("chunk_review", __name__)

_analysis_worker_lock = threading.Lock()
_analysis_worker_started = False
_analysis_worker_wakeup = threading.Event()

# In-memory job registry for async embedding-generation runs (separate from
# _analysis_jobs — different job shape, polled via /embedding_job/<job_id>).
_embedding_jobs: dict[str, dict] = {}

ALLOWED_STATUSES = {"pending", "approved", "needs_reanalysis", "split_requested", "split", "skipped"}
ALLOWED_TYPES = {"TEMAT", "ZRODLA", "REKLAMA", "SZUM"}
ALLOWED_RUN_STATUSES = {"created", "in_review", "reviewed", "superseded"}


def _analysis_job_dict(job: DocumentAnalysisJob) -> dict:
    params = job.parameters or {}
    return {
        "id": job.id, "status": job.status, "doc_id": job.document_id,
        "run_id": job.run_id, "model": params.get("model"), "mode": params.get("mode"),
        "chunk_count": job.chunk_count, "ad_count": job.ad_count,
        "topic_section_count": job.topic_section_count, "progress": job.progress,
        "error": job.error,
        "automatic": bool(params.get("automatic")),
        "result": params.get("result"),
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def _update_analysis_job(job_id: str, **values) -> None:
    """Commit a small progress/status update from the worker."""
    from library.db.engine import get_session

    session = get_session()
    try:
        job = session.get(DocumentAnalysisJob, job_id)
        if job is not None:
            for key, value in values.items():
                setattr(job, key, value)
            session.commit()
    except Exception:
        session.rollback()
        logger.exception("failed to update persistent analysis job %s", job_id)
    finally:
        session.close()


_ANALYSIS_COORDINATOR_LOCK_KEY = 92440017
_ANALYSIS_ELECTION_RETRY_SECONDS = 10


def _elect_analysis_coordinator(session_factory, *, sleep=time.sleep, retry_seconds=None):
    """Return the session holding the coordinator advisory lock, or None.

    None means another process already owns the lock. A database error (for
    example "the database system is starting up" right after a NAS reboot) is
    retried until the database answers: giving up there would leave the queue
    without any consumer until the next backend restart, because
    start_analysis_worker() never starts a second thread. The returned session
    must stay open — the lock lives as long as its connection.
    """
    delay = _ANALYSIS_ELECTION_RETRY_SECONDS if retry_seconds is None else retry_seconds
    while True:
        coordinator = session_factory()
        try:
            is_owner = coordinator.scalar(
                sa_text("SELECT pg_try_advisory_lock(:key)"), {"key": _ANALYSIS_COORDINATOR_LOCK_KEY}
            )
        except Exception:
            coordinator.close()
            logger.exception("analysis queue coordinator election failed; retrying in %s s", delay)
            sleep(delay)
            continue
        if not is_owner:
            coordinator.close()
            return None
        return coordinator


def _analysis_worker() -> None:
    """Process persistent analysis jobs sequentially."""
    from library.db.engine import get_session
    from library.document_analysis_service import DocumentAnalysisService

    # Flask's debug reloader (and a future multi-worker WSGI deployment) may
    # import this module in more than one process. A session-level PostgreSQL
    # advisory lock elects exactly one queue coordinator across all of them.
    coordinator = _elect_analysis_coordinator(get_session)
    if coordinator is None:
        logger.info("analysis queue worker inactive; another process owns the coordinator lock")
        return
    logger.info("analysis queue coordinator lock acquired")

    # A process restart interrupts Python work. Put such rows back in the queue;
    # create_run owns its transaction and supersedes any partial predecessor.
    recovery = get_session()
    try:
        recovery.query(DocumentAnalysisJob).filter(
            DocumentAnalysisJob.status == "running"
        ).update({
            DocumentAnalysisJob.status: "queued",
            DocumentAnalysisJob.progress: "Wznowiono po restarcie backendu",
            DocumentAnalysisJob.started_at: None,
        })
        recovery.commit()
    except Exception:
        recovery.rollback()
        logger.exception("analysis queue recovery failed")
    finally:
        recovery.close()

    while True:
        claim = get_session()
        job_id = None
        params: dict = {}
        doc_id = None
        try:
            job = claim.scalars(
                select(DocumentAnalysisJob)
                .where(DocumentAnalysisJob.status == "queued")
                .order_by(DocumentAnalysisJob.created_at)
                .with_for_update(skip_locked=True)
                .limit(1)
            ).first()
            if job is not None:
                job.status = "running"
                job.started_at = datetime.utcnow()
                job.progress = "Startowanie..."
                job.error = None
                job_id, doc_id, params = job.id, job.document_id, dict(job.parameters or {})
                claim.commit()
        except Exception:
            claim.rollback()
            logger.exception("analysis queue claim failed")
        finally:
            claim.close()

        if job_id is None:
            _analysis_worker_wakeup.wait(5)
            _analysis_worker_wakeup.clear()
            continue

        work = get_session()
        try:
            from library.llm_usage.context import llm_usage_context
            service = DocumentAnalysisService(work)
            with llm_usage_context(document_id=doc_id, analysis_job_id=job_id):
                document_enriched = False
                reuse_existing_entities = bool(params.get("reuse_existing_entities"))
                if params.get("enrich_document"):
                    from library.document_enrichment import refresh_document_enrichment

                    document = work.get(Document, doc_id)
                    refresh_document_enrichment(
                        work, document, params["model"],
                        progress_fn=lambda msg: _update_analysis_job(job_id, progress=msg),
                        reuse_existing_entities=reuse_existing_entities,
                    )
                    document_enriched = True
                # Automatic runs persist their run id in the same commit as
                # the chunks. A restart can pick up at the review boundary.
                checkpoint = work.get(DocumentAnalysisJob, job_id).run_id if params.get("automatic") else None
                run = work.get(DocumentAnalysisRun, checkpoint) if checkpoint else service.create_run(
                    doc_id=doc_id,
                    model=params["model"], chunk_size=params["chunk_size"],
                    no_synthesis=params["no_synthesis"],
                    progress_fn=lambda msg: _update_analysis_job(job_id, progress=msg),
                    mode=params["mode"], split_only=params["split_only"],
                    reclean=params["reclean"],
                    scope_chapter=params.get("scope_chapter"),
                    document_enriched=document_enriched,
                    reuse_existing_entities=reuse_existing_entities,
                    **({"automatic_job_id": job_id} if params.get("automatic") else {}),
                )
                automatic_progress = automatic.complete_automatic_run(
                    work, run, job_id, lambda msg: _update_analysis_job(job_id, progress=msg),
                ) if params.get("automatic") else None
            auto_finalized = False
            if params.get("auto_finalize_single"):
                chunks = work.scalars(
                    select(DocumentChunk)
                    .where(DocumentChunk.run_id == run.id)
                    .order_by(DocumentChunk.position)
                ).all()
                document = work.get(Document, doc_id)
                if (
                    document is not None
                    and document.processing_status == "MD_SIMPLIFIED"
                    and run.mode == "article"
                    and run.scope is None
                    and len(chunks) == 1
                    and chunks[0].type == "TEMAT"
                ):
                    automatic.approve_and_close_review(run, chunks)
                    work.commit()
                    from library.document_analysis_service import generate_embeddings_from_run

                    generate_embeddings_from_run(
                        work, run.id,
                        progress_fn=lambda msg: _update_analysis_job(
                            job_id, progress=f"Automatyczny embedding: {msg}",
                        ),
                    )
                    auto_finalized = True
            ad_count = sum(1 for chunk in run.chunks if chunk.type == "REKLAMA")
            _update_analysis_job(
                job_id, status="done", run_id=run.id,
                chunk_count=len(run.chunks), ad_count=ad_count,
                topic_section_count=len(run.topic_sections),
                progress=automatic_progress or (
                    "Gotowe automatycznie: 1 zatwierdzony chunk i embedding"
                    if auto_finalized
                    else f"Gotowe: {len(run.chunks)} chunków, {len(run.topic_sections)} sekcji"
                ),
                finished_at=datetime.utcnow(),
            )
        except Exception as exc:
            work.rollback()
            logger.exception("background analysis failed for doc %s", doc_id)
            _update_analysis_job(
                job_id, status="failed", error=str(exc),
                progress="Analiza nie powiodła się", finished_at=datetime.utcnow(),
            )
        finally:
            work.close()


def start_analysis_worker() -> None:
    """Start the process-local queue worker once (safe to call repeatedly)."""
    global _analysis_worker_started
    if not deploy_slot.consumes_analysis_queue():
        return
    with _analysis_worker_lock:
        if _analysis_worker_started:
            return
        _analysis_worker_started = True
        threading.Thread(
            target=_analysis_worker, daemon=True, name="document-analysis-worker",
        ).start()


def _start_embedding_job(run_id: int, document_id: int) -> str:
    """Start background indexing for a reviewed run and return its job id."""
    job_id = uuid.uuid4().hex[:8]
    _embedding_jobs[job_id] = {
        "status": "running", "run_id": run_id, "document_id": document_id, "result": None,
        "error": None, "progress": "Startowanie...",
    }

    def _run_embeddings() -> None:
        from library.db.engine import get_session
        from library.document_analysis_service import generate_embeddings_from_run

        job_session = get_session()
        try:
            def _progress(msg: str) -> None:
                _embedding_jobs[job_id]["progress"] = msg

            result = generate_embeddings_from_run(job_session, run_id, progress_fn=_progress)
            # Embedding is the end of the default YouTube workflow.  Reader
            # enrichments (timeline, tone, periods, provenance and control
            # questions) are deliberately requested from the UI when useful;
            # running them here made a cheap indexing action unexpectedly
            # expensive.
            _embedding_jobs[job_id].update({
                "status": "done", "result": result,
                "progress": f"Gotowe: {result['embeddings_created']} embeddingów "
                            f"z {result['chunks_considered']} chunków",
            })
        except ValueError as exc:
            _embedding_jobs[job_id].update({"status": "failed", "error": str(exc)})
        except Exception as exc:
            logger.exception("background embedding generation failed for run %d", run_id)
            _embedding_jobs[job_id].update({"status": "failed", "error": str(exc)})
        finally:
            job_session.close()

    threading.Thread(
        target=_run_embeddings, daemon=True, name=f"embeddings-{job_id}",
    ).start()
    return job_id


def _removed_lines_diff(old_text: str, new_text: str) -> list[str]:
    """Return non-empty lines (stripped) present in old_text but absent from new_text.

    Whole-line set difference, order preserved from old_text. A line still
    present elsewhere in new_text is not reported even if one of its
    occurrences was removed — good enough for cleaner-rule mining.
    """
    new_lines = {ln.strip() for ln in new_text.split("\n")}
    seen: set[str] = set()
    removed: list[str] = []
    for ln in old_text.split("\n"):
        stripped = ln.strip()
        if stripped and stripped not in new_lines and stripped not in seen:
            seen.add(stripped)
            removed.append(stripped)
    return removed


def _log_removed_lines(session, *, document_id: int, run_id: int | None,
                       chunk_id: int | None, lines: list[str], source: str) -> int:
    """Queue DocumentRemovedLine rows on the session (no commit). Returns row count.

    Removed lines feed cleaner-rule mining (article_cleaner.py / site_rules.json):
    aggregate what the automatic cleanup missed and humans had to remove.
    """
    count = 0
    for line in lines:
        if not line or not line.strip():
            continue
        session.add(DocumentRemovedLine(
            document_id=document_id, run_id=run_id, chunk_id=chunk_id,
            source=source, line_text=line.strip(),
        ))
        count += 1
    return count


def _parse_segments(text_raw: str | None) -> list[dict]:
    if not text_raw or not text_raw.strip().startswith("["):
        return []
    try:
        segs = json.loads(text_raw.strip())
        if isinstance(segs, list) and segs and "start" in segs[0]:
            return segs
    except (ValueError, KeyError, IndexError):
        pass
    return []


_WORD_CHAR = re.compile(r"\w", re.UNICODE)


def _find_span_match(original: str, raw_span: str) -> tuple[re.Match | None, str, str | None]:
    """Whitespace-tolerant search for a user-selected span inside `original`.

    A browser text selection is single-spaced, but original_text (and raw
    transcript segments) can be hard-wrapped mid-sentence with embedded
    newlines — treat each whitespace run in the (normalized) span as \\s+
    against `original`. Returns (match, normalized_span, error_message); on
    success error_message is None, on failure match is None.
    Shared by POST /chunk/<id>/remove_span and execute_split's split_at_text.
    """
    span = re.sub(r"\s+", " ", raw_span or "").strip()
    if not span:
        return None, span, "text must be a non-empty string"
    pattern = re.compile(r"\s+".join(re.escape(word) for word in span.split()))
    match = pattern.search(original)
    if match is None:
        return None, span, "text not found in this chunk's original_text"
    return match, span, None


def _starts_mid_word(original: str, match: re.Match, span: str) -> bool:
    """True when the character right before the match and the span's own
    first character are both word characters — the match starts by splitting
    a word in half rather than at a real boundary."""
    return bool(
        match.start() > 0 and _WORD_CHAR.match(original[match.start() - 1])
        and span[:1] and _WORD_CHAR.match(span[0])
    )


def _ends_mid_word(original: str, match: re.Match, span: str) -> bool:
    """Same as _starts_mid_word, mirrored at the match's end."""
    return bool(
        match.end() < len(original) and _WORD_CHAR.match(original[match.end()])
        and span[-1:] and _WORD_CHAR.match(span[-1])
    )


TEXT_PREVIEW_CHARS = 200


def _chunk_to_dict(
    c: DocumentChunk, has_embeddings: bool | None = None, lite: bool = False, doc_url: str | None = None,
) -> dict:
    """Serialize a chunk. lite=True drops the full texts (book-sized runs are
    lazy-loaded per section) and ships a short preview + length instead.
    doc_url lets caption categorization recognize the publisher's own photo agency."""
    text = c.corrected_text or c.original_text or ""
    from library.article_quality import photo_caption_candidates

    caption_candidates = photo_caption_candidates(c.original_text or "", doc_url) if not lite else []
    return {
        "id": c.id,
        "position": c.position,
        "type": c.type,
        "topic": c.topic,
        "original_text": None if lite else c.original_text,
        "corrected_text": None if lite else c.corrected_text,
        "prompt_versions": c.prompt_versions,
        "text_length": len(text),
        "text_preview": text[:TEXT_PREVIEW_CHARS] if lite else None,
        "summary": c.summary,
        "seg_start": c.seg_start,
        "seg_end": c.seg_end,
        "rewrite_ratio": c.rewrite_ratio,
        "status": c.status,
        "split_at_seg": c.split_at_seg,
        "split_first_type": c.split_first_type,
        "split_second_type": c.split_second_type,
        "obsidian_note_paths": c.obsidian_note_paths or [],
        "obsidian_note_not_needed": bool(c.obsidian_note_not_needed),
        "removed_text_spans": c.removed_text_spans or [],
        "has_embeddings": bool(has_embeddings) if has_embeddings is not None else None,
        "photo_caption_line_indices": [item["line_index"] for item in caption_candidates],
    }


def _video_chapters_seconds(doc: Document | None) -> list[dict]:
    """YouTube description chapters (Document.chapter_list) as {position, title, start_seconds}.

    Distinct from detect_chapters()'s markdown H1/H2 chapters (char offsets in
    text_md, article-mode scoping) — these are video timestamps, used to tell
    a transcript chunk (seg_start in seconds) which chapter it falls in.
    """
    if doc is None or not doc.chapter_list:
        return []
    from library.text_transcript import chapters_text_to_list, time_to_seconds
    try:
        parsed = chapters_text_to_list(doc.chapter_list)
    except Exception:
        logger.warning("Failed to parse chapter_list for document %d", doc.id)
        return []
    return [
        {"position": i + 1, "title": ch["title"], "start_seconds": time_to_seconds(ch["start"])}
        for i, ch in enumerate(parsed)
    ]


def _chunk_chapters(
    seg_start_idx: int | None, seg_end_idx: int | None,
    segments: list[dict], video_chapters: list[dict], starts: list[int], original_text: str = "",
) -> list[str]:
    """video_chapters/starts are seconds-based (see _video_chapters_seconds);
    seg_start_idx/seg_end_idx are a chunk's indices into `segments` (transcript
    entries) — look up actual video timestamps before comparing against chapter
    starts.

    Returns every chapter the chunk's [seg_start, seg_end) span touches, in
    order: the chapter active at seg_start (if any), followed by any further
    chapters that *start* inside the span. A chunk normally touches one chapter;
    after merge_with_next swallows a chunk that used to be a chapter's first
    chunk, the merged chunk's span crosses into that chapter too — without this,
    the chapter would silently disappear from the chunk list instead of showing
    up (fully-covered) inside the merged chunk.
    """
    # Explicit H2 headings also cover user-created chapters without timestamps.
    headings = re.findall(r"^## ([^\r\n]+)", original_text, re.MULTILINE)
    if headings:
        return list(dict.fromkeys(title.strip() for title in headings))
    if seg_start_idx is None or not video_chapters or not segments:
        return []
    if not (0 <= seg_start_idx < len(segments)):
        return []
    start_seconds = segments[seg_start_idx].get("start")
    if start_seconds is None:
        return []
    if seg_end_idx is not None and 0 <= seg_end_idx < len(segments):
        end_seconds = segments[seg_end_idx].get("start")
    elif segments:
        last_seconds = segments[-1].get("start")
        end_seconds = None if last_seconds is None else last_seconds + 1
    else:
        end_seconds = None

    idx = bisect.bisect_right(starts, start_seconds) - 1
    titles = [] if idx < 0 else [video_chapters[idx]["title"]]
    for chapter in video_chapters[idx + 1:]:
        if end_seconds is not None and chapter["start_seconds"] >= end_seconds:
            break
        titles.append(chapter["title"])
    return titles


# ---------------------------------------------------------------------------
# API: GET /analysis_runs
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/analyze_chunks
# ---------------------------------------------------------------------------

@bp.route("/document/<int:doc_id>/analyze_chunks", methods=["POST"])
def analyze_document_chunks(doc_id: int):
    """Start an async chunk analysis run for an existing document.

    Body (JSON, all optional):
        model        — LLM model name (default: library.default_models.DEFAULT_LLM_MODEL)
        chunk_size   — max chars per chunk (default: 5000)
        no_synthesis — skip final synthesis step (default: false)
        mode         — "transcript" (default) or "article"
        split_only   — split into chunks without any LLM analysis (default: false)
        auto_finalize_single — for a reviewed MD_SIMPLIFIED article, automatically
                       approve, close review and embed when the split has one chunk
        scope_chapter — 1-based chapter position (see GET /document/<id>/chapters);
                       analyze only that chapter (article mode only)

    Returns immediately with {job_id}. Poll GET /analysis_job/<job_id> for status.
    """
    from library.document_analysis_service import ANALYSIS_MODES

    data = request.get_json(silent=True) or {}
    model = data.get("model", DEFAULT_LLM_MODEL)
    chunk_size = int(data.get("chunk_size", 5000))
    no_synthesis = bool(data.get("no_synthesis", False))
    mode = data.get("mode", "transcript")
    split_only = bool(data.get("split_only", False))
    auto_finalize_single = bool(data.get("auto_finalize_single", False))
    reclean = bool(data.get("reclean", False))
    scope_chapter = data.get("scope_chapter")
    enrich_document = bool(data.get("enrich_document", mode == "article" and scope_chapter is None))
    if mode not in ANALYSIS_MODES:
        return jsonify({"status": "error", "message": f"Invalid mode: {mode}"}), 400
    if reclean and mode != "article":
        return jsonify({"status": "error", "message": "reclean requires article mode"}), 400
    if auto_finalize_single and (mode != "article" or not split_only):
        return jsonify({
            "status": "error",
            "message": "auto_finalize_single requires article mode with split_only",
        }), 400
    if scope_chapter is not None:
        try:
            scope_chapter = int(scope_chapter)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "scope_chapter must be an integer"}), 400
        if mode != "article":
            return jsonify({"status": "error", "message": "scope_chapter requires article mode"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id, with_for_update={"key_share": True})
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    # An explicit NER refresh is an earlier review step. It stays valid until
    # a write to the canonical text clears this marker (DocumentService and
    # the cleanup endpoint do that), so a chunk run must not repeat it.
    reuse_existing_entities = bool(doc.entities_checked_at)
    from library.document_editing import document_has_embeddings
    if document_has_embeddings(session, doc_id):
        return jsonify({
            "status": "error",
            "message": "Document has embeddings. Reopen it for editing before starting a new analysis.",
        }), 409
    active = automatic.active_analysis_job(session, doc_id)
    if active is not None:
        return jsonify({
            "status": "already_active", "job_id": active.id, "doc_id": doc_id,
            "job": _analysis_job_dict(active),
        })

    return _enqueue_chunk_analysis(session, doc_id, {
        "model": model, "chunk_size": chunk_size,
        "no_synthesis": no_synthesis, "mode": mode,
        "split_only": split_only,
        "auto_finalize_single": auto_finalize_single,
        "enrich_document": enrich_document,
        "reuse_existing_entities": reuse_existing_entities,
        "reclean": reclean, "scope_chapter": scope_chapter,
    })


def _enqueue_chunk_analysis(session, doc_id, parameters):
    job_id = uuid.uuid4().hex
    session.add(DocumentAnalysisJob(
        id=job_id, document_id=doc_id, status="queued", parameters=parameters,
        progress="Oczekuje w kolejce",
    ))
    session.commit()
    start_analysis_worker()
    _analysis_worker_wakeup.set()
    return jsonify({"status": "queued", "job_id": job_id, "doc_id": doc_id})


@bp.route("/document/<int:doc_id>/process_automatically", methods=["POST"])
def process_document_automatically(doc_id: int):
    """Preview or queue whole-document chunk analysis, review and indexing."""
    from flask import g

    auth = getattr(g, "auth", None)
    if auth is None or auth.kind not in {"user", "service"}:
        abort(403, "User or service API key required")
    data = request.get_json(silent=True) if request.get_data(cache=True) else {}
    if (not isinstance(data, dict) or set(data) - {"dry_run", "model", "chunk_size"}
            or type(data.get("dry_run", False)) is not bool):
        abort(400, "Oczekiwano obiektu JSON z opcjonalnymi polami dry_run, model i chunk_size.")
    dry_run = data.get("dry_run", False)
    model = data.get("model", DEFAULT_LLM_MODEL)
    chunk_size = data.get("chunk_size", 5000)
    if not isinstance(model, str) or not model.strip() or len(model) > 100:
        abort(400, "Podaj poprawną nazwę modelu.")
    if type(chunk_size) is not int or not 500 <= chunk_size <= 20000:
        abort(400, "Rozmiar fragmentu musi być liczbą całkowitą od 500 do 20 000.")

    session = get_scoped_session()
    doc = session.get(Document, doc_id, with_for_update=None if dry_run else {"key_share": True})
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    mode = automatic.MODES.get(doc.document_type)
    indexing_active = any(
        job["document_id"] == doc_id and job["status"] == "running" for job in _embedding_jobs.copy().values()
    )
    reasons = automatic.processing_blocks(session, doc, indexing_active=indexing_active)
    plan = {
        "mode": mode, "model": model, "chunk_size": chunk_size,
        "steps": ["analyze_chunks", "review_chunks", "generate_embeddings"] if mode else [],
        "max_noise_percent": automatic.MAX_NOISE_PERCENT,
    }
    if dry_run:
        return jsonify(doc_id=doc_id, dry_run=True, allowed=not reasons, plan=plan, reasons=reasons)
    if reasons:
        return jsonify(status="error", message=" ".join(reasons), reasons=reasons), 409
    return _enqueue_chunk_analysis(session, doc_id, {
        "automatic": True, "mode": mode, "model": model, "chunk_size": chunk_size,
        "no_synthesis": True, "split_only": False, "reclean": False,
    }), 202


@bp.route("/transcript_chapters/model", methods=["GET", "PUT"])
def transcript_chapters_model():
    from library import app_settings, llm_model_registry, transcript_chapter_suggester as suggester

    session = get_scoped_session()
    if request.method == "PUT":
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or "model" not in body:
            abort(400, "model is required")
        model = body["model"]
        if model is not None and (
            not isinstance(model, str) or not llm_model_registry.is_selectable(model, suggester.TASK)
        ):
            abort(400, "unknown model")
        app_settings.set_setting(session, suggester.SETTING_KEY, model)
    return jsonify({"default_model": suggester.default_model(session),
                    "saved": isinstance(app_settings.get_setting(session, suggester.SETTING_KEY), str),
                    "models": llm_model_registry.selectable_models(suggester.TASK)})


@bp.route("/document/<int:doc_id>/suggest_chapters", methods=["POST"])
@bp.route("/document/<int:doc_id>/apply_chapters", methods=["POST"])
def document_ai_chapters(doc_id: int):
    from library import llm_model_registry, transcript_chapter_suggester as suggester
    from library.document_editing import document_has_embeddings
    from library.transcript_chapter_boundaries import parse_sections

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404)
    if doc.document_type not in ("youtube", "movie") or not (doc.text or "").strip():
        return jsonify(status="error", message="Wymagana jest transkrypcja filmu."), 400
    if any(section.heading for section in parse_sections(doc.text)):
        return jsonify(status="error", message="Transkrypcja ma już nagłówki rozdziałów."), 409
    if document_has_embeddings(session, doc_id):
        return jsonify(status="error", message="Najpierw otwórz dokument do edycji (istnieją embeddingi)."), 409
    active = session.scalar(select(DocumentAnalysisJob.id).where(
        DocumentAnalysisJob.document_id == doc_id,
        DocumentAnalysisJob.status.in_(("queued", "running")),
    ).limit(1))
    if active is not None:
        return jsonify(status="error", message="Analiza dokumentu jest w toku."), 409
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(status="error", message="Wymagany jest obiekt JSON."), 400
    if request.path.endswith("/apply_chapters"):
        if "expected_text_sha256" in body and body["expected_text_sha256"] != suggester.text_sha256(doc.text):
            return jsonify(status="error", message="Transkrypcja zmieniła się. Pobierz nowe propozycje."), 409
        try:
            updated = suggester.apply_chapters(doc.text, body.get("chapters"))
        except ValueError as exc:
            return jsonify(status="error", message=str(exc)), 400
        count = sum(bool(section.heading) for section in parse_sections(updated))
        stale_runs = _chapter_boundary_run_count(session, doc_id)
        applied = suggester.applied_prompt_versions(doc.text, body["chapters"], body.get("prompt_version"))
        doc.text = updated
        doc.set_segmentation_prompt_versions({"chapters": applied} if applied else None)
        doc.chapter_types = ["TEMAT"] * count
        doc.chapter_notes = [""] * count
        session.commit()
        return jsonify(status="ok", chapter_count=count, stale_analysis_runs=stale_runs)
    model = body.get("model") or suggester.default_model(session)
    if not isinstance(model, str) or not llm_model_registry.is_selectable(model, suggester.TASK):
        return jsonify(status="error", message="Nieznany model."), 400
    if "dry_run" in body and type(body["dry_run"]) is not bool:
        return jsonify(status="error", message="dry_run musi być wartością logiczną."), 400
    if body.get("dry_run"):
        models = llm_model_registry.selectable_models(suggester.TASK)
        details = next((item for item in models if item["id"] == model), {})
        items = suggester.sentences(doc.text)
        return jsonify(status="ok", candidates=suggester.candidates(doc.text, details, items), models=[
            dict(item, candidates=suggester.candidates(doc.text, item, items)) for item in models
        ], default_model=suggester.default_model(session), model_context=details)
    try:
        result = suggester.suggest_chapters(doc.text, model=model, document_id=doc_id)
    except Exception:
        logger.exception("Chapter suggestions failed for %s", doc_id)
        return jsonify(status="error", error_code="model_call_failed", message="Wywołanie modelu nie powiodło się."), 502
    return jsonify(result), 200 if result["status"] == "ok" else 502


@bp.route("/document/<int:doc_id>/paragraphize_transcript", methods=["POST"])
def paragraphize_document_transcript(doc_id: int):
    """Add Bielik-selected paragraph spacing to a chaptered video transcript.

    The operation is deliberately unavailable after embedding generation:
    paragraph boundaries affect all later chunk offsets.  It writes only
    ``Document.text`` and retains the original H1/H2 chapter headings.
    """
    from library.document_editing import document_has_embeddings
    from library.transcript_paragraphs import apply_paragraphization, paragraphize_chapter, paragraphize_transcript

    # Optional {"position": N} limits the work to one "##" chapter (the /ner/:id page).
    body = request.get_json(silent=True) or {}
    position = body.get("position") if isinstance(body, dict) else None
    if position is not None and (type(position) is not int or position < 0):
        return jsonify({"status": "error", "message": "position must be a non-negative integer"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    if document_has_embeddings(session, doc_id):
        return jsonify({
            "status": "error",
            "message": "Document has embeddings. Reopen it for editing before paragraphizing the transcript.",
        }), 409
    active = session.scalar(
        select(DocumentAnalysisJob.id).where(
            DocumentAnalysisJob.document_id == doc_id,
            DocumentAnalysisJob.status.in_(("queued", "running")),
        ).limit(1)
    )
    if active is not None:
        return jsonify({"status": "error", "message": "Document analysis is currently running"}), 409

    from library.document_busy import DocumentBusy, busy_response, claim_document

    # The model run takes minutes and ends by replacing Document.text; NER and the other
    # detections read that text, so they exclude each other per document (409 for the loser).
    try:
        with claim_document(doc_id, "podział na akapity"):
            if position is None:
                result = paragraphize_transcript(
                    doc.text, document_id=doc_id, chapter_types=getattr(doc, "chapter_types", None),
                )
            else:
                result = paragraphize_chapter(doc.text, position, document_id=doc_id)
            apply_paragraphization(doc, result)
            session.commit()
    except DocumentBusy as busy:
        body, status = busy_response(busy)
        return jsonify(body), status
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception:
        logger.exception("Transcript paragraphization failed for document %s", doc_id)
        return jsonify({"status": "error", "message": "Paragraphization by the language model failed"}), 502

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "chapter_count": result.chapter_count,
        "paragraph_count": result.paragraph_count,
        "model_calls": result.model_calls,
        "skipped_chapters": result.skipped_chapters,
        "text_length": len(result.text),
        **({"position": position} if position is not None else {}),
    })


@bp.route("/document/<int:doc_id>/apply_outline_chapters", methods=["POST"])
def apply_outline_chapters(doc_id: int):
    """Insert ``##`` chapters into a headerless transcript from its stored outline anchors.

    Uses ``outline_anchors`` approved through ``/lenie-youtube-outline``; no model is
    called. Body: optional ``{"dry_run": true}`` previews titles without writing.
    Refused once the transcript has embeddings, a running analysis or any heading.
    """
    from library.document_editing import document_has_embeddings
    from library.outline_boundaries import apply_anchors_as_chapters

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    payload = request.get_json(silent=True)
    if payload is not None and not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Nieprawidłowe pola żądania."}), 400
    dry_run = (payload or {}).get("dry_run", False)
    if not isinstance(dry_run, bool):
        return jsonify({"status": "error", "message": "Pole dry_run musi być wartością logiczną."}), 400
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    if doc.outline_anchors is None or not (doc.outline_md or "").strip():
        return jsonify({"status": "error",
                        "message": "Brak zatwierdzonych kotwic spisu treści. Użyj skilla /lenie-youtube-outline."}), 400
    if re.search(r"^#{1,2} .+", doc.text, re.MULTILINE):
        return jsonify({"status": "error", "message": "Transkrypcja ma już rozdziały."}), 409
    if document_has_embeddings(session, doc_id):
        return jsonify({
            "status": "error",
            "message": "Document has embeddings. Reopen it for editing before adding chapters.",
        }), 409
    active = session.scalar(
        select(DocumentAnalysisJob.id).where(
            DocumentAnalysisJob.document_id == doc_id,
            DocumentAnalysisJob.status.in_(("queued", "running")),
        ).limit(1)
    )
    if active is not None:
        return jsonify({"status": "error", "message": "Document analysis is currently running"}), 409
    try:
        marked, applied, dropped = apply_anchors_as_chapters(doc.text, doc.outline_md, doc.outline_anchors)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    stale_runs = _chapter_boundary_run_count(session, doc_id)
    if not dry_run:
        anchor_version = doc.outline_anchors.get("prompt_version")
        doc.text = marked
        doc.set_segmentation_prompt_versions({"outline": anchor_version} if anchor_version else None)
        session.commit()
    return jsonify({
        "status": "success", "doc_id": doc_id, "dry_run": dry_run,
        "chapter_count": len(applied), "chapters": applied, "dropped": dropped,
        "has_analysis_runs": bool(stale_runs), "stale_analysis_runs": stale_runs,
        "text_length": len(marked),
    })


def _requested_chapter_position(descriptions):
    """Validate an optional editor chapter position, including the preamble."""
    raw = request.args.get("position")
    if raw is None:
        return None
    try:
        position = int(raw)
    except ValueError:
        raise ValueError("Numer rozdziału musi być liczbą całkowitą.") from None
    if not any(section["position"] == position for section in descriptions):
        raise ValueError("Nie ma rozdziału o podanym numerze.")
    return position


@bp.route("/document/<int:doc_id>/chapter_sections", methods=["GET"])
def document_chapter_sections(doc_id: int):
    """Describe editable H2 chapter boundaries from the authoritative transcript."""
    from library.document_editing import document_has_embeddings
    from library.transcript_chapter_boundaries import chapter_sentences, describe_sections

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    sections = describe_sections(
        doc.text, stored_types=doc.chapter_types, stored_notes=doc.chapter_notes,
        with_sentences="position" not in request.args and request.args.get("with_sentences") == "1",
    )
    try:
        position = _requested_chapter_position(sections)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    if position is not None:
        selected = chapter_sentences(doc.text, position)
        next(section for section in sections if section["position"] == position)["sentences"] = selected["sentences"]
    return jsonify({
        "status": "success", "doc_id": doc_id,
        "sections": sections,
        **({"selected_position": position} if position is not None else {}),
        "has_embeddings": document_has_embeddings(session, doc_id),
        "has_analysis_runs": bool(_chapter_boundary_run_count(session, doc_id)),
    })


@bp.route("/document/<int:doc_id>/chapter_entities", methods=["GET"])
def document_editor_chapter_entities(doc_id: int):
    """Stored entities with local counts and editor chapter numbering."""
    from library.country_adjectives import detect_country_adjectives
    from library.country_group_gazetteer import detect_country_groups
    from library.entity_service import filter_entities_to_text, get_document_entities
    from library.transcript_chapter_boundaries import describe_sections, parse_sections

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    descriptions = describe_sections(doc.text, stored_types=doc.chapter_types)
    try:
        position = _requested_chapter_position(descriptions)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    grouped = get_document_entities(session, doc_id)
    sections = []
    for description, section in zip(
        descriptions, parse_sections(doc.text), strict=True,
    ):
        is_content = description["type"] == "TEMAT" and (position is None or description["position"] == position)
        sections.append({
            "position": description["position"], "type": description["type"],
            "entities": (filter_entities_to_text(grouped, section.body) if is_content
                         else {key: [] for key in grouped}),
            # Named groups of states ("państwa bałtyckie"), found in the chapter text itself.
            "country_groups": detect_country_groups(section.body) if is_content else [],
            # Countries named by an adjective ("rosyjskich"), read from the text, never stored.
            "country_adjectives": detect_country_adjectives(section.body) if is_content else [],
        })
    return jsonify({
        "status": "success", "doc_id": doc_id, "sections": sections,
        "has_entities": any(grouped.values()),
    })


@bp.route("/document/<int:doc_id>/chapter/<int:position>/describe_entities", methods=["POST"])
def document_chapter_describe_entities(doc_id: int, position: int):
    """Propose descriptions for the organizations and persons of one editor chapter that have none (not stored).

    The chapter text is quoted once and every undescribed organization/person of the chapter is answered in
    one JSON object (``library/entity_description_batch.py``, up to six entities per model call). Body:
    ``{"model"?, "dry_run"?}``; ``dry_run`` lists the candidates, the first prompt and the selectable models
    (``models``, ``default_model``) without calling a model.
    Approved texts are saved by the UI through ``PATCH /organizations/<id>`` and ``PATCH /persons/<id>``.
    """
    from library.entity_description_batch import (
        MAX_ENTITIES_PER_CALL, build_prompt, candidates_for_chapter, describe_candidates,
    )
    from library.entity_service import filter_entities_to_text, get_document_entities
    from library.llm_model_registry import is_selectable
    from library.transcript_chapter_boundaries import describe_sections, parse_sections

    body = request.get_json(silent=True) or {}
    model = body.get("model")
    if model is not None and (not isinstance(model, str) or not is_selectable(model)):
        return jsonify({"status": "error", "message": "Nieznany model."}), 400
    dry_run = bool(body.get("dry_run"))

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    descriptions = describe_sections(doc.text, stored_types=doc.chapter_types)
    pairs = [(description, section) for description, section in zip(descriptions, parse_sections(doc.text), strict=True)
             if description["position"] == position]
    if not pairs:
        return jsonify({"status": "error", "message": "Nie ma rozdziału o podanym numerze."}), 404
    description, section = pairs[0]
    if description["type"] != "TEMAT":
        return jsonify({"status": "error", "message": "Rozdział nie jest treścią (reklama, szum lub źródła)."}), 400

    chapter_title = section.heading[3:].strip() if section.heading else ""
    chapter_entities = filter_entities_to_text(get_document_entities(session, doc_id), section.body)
    candidates = candidates_for_chapter(chapter_entities)
    summary = {"status": "success", "position": position, "chapter_title": chapter_title,
               "candidates": [{"key": c.key, "kind": c.kind, "name": c.name, "mentions": c.mentions}
                              for c in candidates]}
    if not candidates:
        return jsonify({**summary, "proposals": [], "model": model, "model_calls": 0,
                        "usage": {"tokens": None, "cost": None, "currency": None}}), 200
    doc_title = getattr(doc, "title", "") or ""
    if dry_run:
        from library.article_tagging import _tagging_model
        from library.llm_model_registry import selectable_models

        return jsonify({**summary, "default_model": _tagging_model(), "models": selectable_models(),
                        "prompt": build_prompt(candidates[:MAX_ENTITIES_PER_CALL], chapter_title,
                                               section.body, doc_title)}), 200
    from library.llm_usage.context import document_usage_context

    from library.review_prompt_provenance import sign_fields

    with document_usage_context(doc_id):
        result = describe_candidates(candidates, chapter_title, section.body, doc_title, model)
    for proposal in result["proposals"]:
        if not proposal["description"]:
            continue
        proposal["proposal_tokens"] = sign_fields(
            session, [proposal["kind"], proposal["registry_id"]], {"description": proposal["description"]},
            {"description": proposal.get("prompt_version")},
        )
    return jsonify({**summary, **result}), 200


def _chapter_boundary_run_count(session, doc_id: int) -> int:
    return session.scalar(select(func.count()).select_from(DocumentAnalysisRun).where(
        DocumentAnalysisRun.document_id == doc_id,
        DocumentAnalysisRun.status != "superseded",
    )) or 0


def _edit_transcript_chapters(doc_id: int, operation, fields: dict[str, type]):
    """Shared guards, strict JSON validation and persistence for chapter edits."""
    from library.document_editing import document_has_embeddings
    from library.transcript_chapter_boundaries import describe_sections, edit_chapter_notes, edit_chapter_types

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    if document_has_embeddings(session, doc_id):
        return jsonify({
            "status": "error",
            "message": "Document has embeddings. Reopen it for editing before moving chapter boundaries.",
        }), 409
    active = session.scalar(
        select(DocumentAnalysisJob.id).where(
            DocumentAnalysisJob.document_id == doc_id,
            DocumentAnalysisJob.status.in_(("queued", "running")),
        ).limit(1)
    )
    if active is not None:
        return jsonify({"status": "error", "message": "Document analysis is currently running"}), 409
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or any(type(payload.get(key)) is not kind for key, kind in fields.items()):
        message = ("Pola position i sentences muszą być liczbami całkowitymi." if "sentences" in fields
                   else "Nieprawidłowe pola żądania lub typy danych.")
        return jsonify({"status": "error", "message": message}), 400
    note_edit = "note" in fields
    try:
        if operation and operation.__name__ == "split_chapter" and "chapter_type" in payload:
            if not isinstance(payload["chapter_type"], str):
                raise ValueError("Nieprawidłowy typ nowego rozdziału.")
        updated = operation(doc.text, **{key: payload[key] for key in fields}) if operation else doc.text
        operation_name = operation.__name__ if operation else "chapter_note" if note_edit else "chapter_type"
        notes = edit_chapter_notes(doc.text, doc.chapter_notes, operation_name, payload["position"], payload.get("note"))
        types, conflict = edit_chapter_types(
            doc.text, doc.chapter_types, operation.__name__ if operation else "move_boundary" if note_edit else "chapter_type",
            payload["position"], payload.get("type"), new_chapter_type=payload.get("chapter_type"),
        )
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    stale_runs = 0 if note_edit else _chapter_boundary_run_count(session, doc_id)
    rename_result = {}
    if operation_name == "rename_chapter":
        from library.transcript_chapter_boundaries import chapter_sentences, rename_chapter_list

        old_title = chapter_sentences(doc.text, payload["position"])["title"]
        doc.chapter_list, list_updated = rename_chapter_list(doc.chapter_list, old_title, payload["title"].strip())
        rename_result["chapter_list_updated"] = list_updated
    if operation:
        doc.text = updated
    if operation_name != "rename_chapter":
        doc.chapter_types = types
        doc.chapter_notes = notes
    session.commit()
    return jsonify({
        "status": "success", "doc_id": doc_id, "sections": describe_sections(updated, stored_types=types, stored_notes=notes),
        **({"type_conflict": conflict} if conflict else {}),
        **rename_result,
        "has_embeddings": False, "has_analysis_runs": bool(stale_runs), "stale_analysis_runs": stale_runs,
    })


@bp.route("/document/<int:doc_id>/chapter_note", methods=["POST"])
def set_document_chapter_note(doc_id: int):
    return _edit_transcript_chapters(doc_id, None, {"position": int, "note": str})


@bp.route("/document/<int:doc_id>/chapter_type", methods=["POST"])
def set_document_chapter_type(doc_id: int):
    return _edit_transcript_chapters(doc_id, None, {"position": int, "type": str})


@bp.route("/document/<int:doc_id>/move_chapter_boundary", methods=["POST"])
def move_document_chapter_boundary(doc_id: int):
    from library.transcript_chapter_boundaries import move_boundary

    return _edit_transcript_chapters(doc_id, move_boundary, {"position": int, "sentences": int})


@bp.route("/document/<int:doc_id>/split_chapter", methods=["POST"])
def split_document_chapter(doc_id: int):
    from library.transcript_chapter_boundaries import split_chapter

    return _edit_transcript_chapters(doc_id, split_chapter, {"position": int, "sentence_index": int, "title": str})


@bp.route("/document/<int:doc_id>/rename_chapter", methods=["POST"])
def rename_document_chapter(doc_id: int):
    from library.transcript_chapter_boundaries import rename_chapter

    return _edit_transcript_chapters(doc_id, rename_chapter, {"position": int, "title": str})


@bp.route("/document/<int:doc_id>/merge_chapter", methods=["POST"])
def merge_document_chapter(doc_id: int):
    from library.transcript_chapter_boundaries import merge_chapter

    return _edit_transcript_chapters(doc_id, merge_chapter, {"position": int})


@bp.route("/document/<int:doc_id>/chapter_sections/<int:position>/sentences", methods=["GET"])
def document_chapter_sentences(doc_id: int, position: int):
    from library.transcript_chapter_boundaries import chapter_sentences

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not (doc.text or "").strip():
        return jsonify({"status": "error", "message": "Document has no transcript text"}), 400
    try:
        result = chapter_sentences(doc.text, position)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    return jsonify({"status": "success", **result})


@bp.route("/document/<int:doc_id>/split_preview", methods=["GET", "POST"])
def split_preview(doc_id: int):
    """Preview how a document would split into chunks — no LLM calls, no DB writes.

    Query params: mode (article|transcript, default article), chunk_size (default 5000),
    scope_chapter (1-based chapter position — article mode only).
    Transcript sizes are approximate (speaker labeling happens only in a real run).
    """
    from library.document_analysis_service import ANALYSIS_MODES, _extract_text
    from library.text_functions import detect_chapters, split_markdown_into_chunks, split_text_into_sentence_chunks

    mode = request.args.get("mode", "article")
    chunk_size = request.args.get("chunk_size", 5000, type=int)
    scope_chapter = request.args.get("scope_chapter", type=int)
    reclean = request.args.get("reclean", "0").lower() in {"1", "true", "yes"}
    if mode not in ANALYSIS_MODES:
        return jsonify({"status": "error", "message": f"Invalid mode: {mode}"}), 400
    if not 500 <= chunk_size <= 50000:
        return jsonify({"status": "error", "message": f"chunk_size out of range: {chunk_size}"}), 400
    if scope_chapter is not None and mode != "article":
        return jsonify({"status": "error", "message": "scope_chapter requires article mode"}), 400
    if reclean and mode != "article":
        return jsonify({"status": "error", "message": "reclean requires article mode"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    submitted = request.get_json(silent=True) if request.method == "POST" else None
    submitted_text = (submitted or {}).get("text")
    if submitted_text is not None:
        text = str(submitted_text)
        field = "request"
    else:
        text, field = _extract_text(doc, prefer_md=(mode == "article"))
    if not text:
        return jsonify({"status": "error", "message": "Document has no usable text"}), 400

    # ``clean_article_text`` contains heuristics for extracted web articles.
    # An email has no portal chrome; applying those generic rules to a
    # newsletter can remove legitimate message content.  Email boilerplate is
    # handled separately by sender-specific footer rules on import/edit.
    if reclean and doc.document_type != "email":
        from library.article_cleaner import clean_article_text

        text = clean_article_text(text, doc.url or "")["text"]
        if not text:
            return jsonify({"status": "error", "message": "Document is empty after cleanup"}), 400

    scope_title = None
    if mode == "article":
        if scope_chapter is not None:
            chapters = detect_chapters(text)
            if not chapters:
                return jsonify({
                    "status": "error",
                    "message": "Document has no detectable chapters (H1/H2 headers)",
                }), 400
            match = next((c for c in chapters if c["position"] == scope_chapter), None)
            if match is None:
                return jsonify({
                    "status": "error",
                    "message": f"scope_chapter {scope_chapter} out of range (1..{len(chapters)})",
                }), 400
            text = text[match["char_start"]:match["char_end"]].strip()
            scope_title = match["title"]
        parts = split_markdown_into_chunks(text, chunk_size)
    else:
        from library.chunk_llm_analysis import remove_speech_fillers
        parts = split_text_into_sentence_chunks(remove_speech_fillers(text), chunk_size)

    return jsonify({
        "status": "success",
        "mode": mode,
        "chunk_size": chunk_size,
        "source_field": field,
        "reclean": reclean,
        "scope_chapter": scope_chapter,
        "scope_title": scope_title,
        "text_length": len(text),
        "chunk_count": len(parts),
        "chunk_sizes": [len(p) for p in parts],
    })


@bp.route("/document/<int:doc_id>/next_for_analysis", methods=["GET"])
def next_document_for_analysis(doc_id: int):
    """Return the next document with usable text and no completed review."""
    session = get_scoped_session()
    has_text = or_(
        func.length(Document.text) > 100,
        func.length(Document.text_md) > 100,
        func.length(Document.text_raw) > 100,
    )
    has_completed_run = select(DocumentAnalysisRun.id).where(
        DocumentAnalysisRun.document_id == Document.id,
        DocumentAnalysisRun.status == "reviewed",
    ).exists()

    def find_next(before_current: bool):
        stmt = select(Document.id, Document.title).where(
            Document.id != doc_id,
            has_text,
            ~has_completed_run,
        )
        if before_current:
            stmt = stmt.where(Document.id < doc_id)
        return session.execute(stmt.order_by(Document.id.desc()).limit(1)).first()

    row = find_next(True) or find_next(False)
    if row is None:
        return jsonify({"status": "success", "document": None})
    return jsonify({
        "status": "success",
        "document": {"id": row.id, "title": row.title},
    })


def _site_rules_file_status() -> dict:
    """Check whether data/site_rules.json is actually present and non-empty
    on THIS runtime — distinct from the per-portal rules baked into
    article_cleaner.py/article_extractor.py, which reclean_preview's
    ``portal`` field already covers.

    site_rules.json is read fresh on every webpage_text_clean() call (no
    cache), so a missing/empty file at download time silently produces no
    cleanup — the rules exist in the repo/image but a runtime volume mount
    can shadow data/ and hide them (this happened on the NAS deployment:
    the named volume on /app/data pre-dated the file and was never
    refreshed with it). Surfacing this here turns a silent "cleaning did
    nothing" into an actionable configuration diagnostic.
    """
    import os

    from library.config_loader import load_config
    from library.website.website_download_context import load_site_rules

    path = load_config().get("SITE_RULES_PATH", "data/site_rules.json")
    if not os.path.isfile(path):
        return {"ok": False, "path": path, "reason": "missing"}
    if not load_site_rules(path):
        return {"ok": False, "path": path, "reason": "empty_or_invalid"}
    return {"ok": True, "path": path, "reason": None}


@bp.route("/document/<int:doc_id>/reclean_preview", methods=["POST"])
def reclean_preview(doc_id: int):
    """Preview current deterministic cleanup and optionally save it explicitly."""
    from library.article_cleaner import clean_article_text
    from library.document_analysis_service import _extract_text

    data = request.get_json(silent=True) or {}
    save = bool(data.get("save", False))
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if save:
        from library.document_editing import document_has_embeddings
        if document_has_embeddings(session, doc_id):
            return jsonify({
                "status": "error",
                "message": "Document has embeddings. Reopen it for editing before changing Markdown.",
            }), 409

    before, field = _extract_text(doc, prefer_md=True)
    if not before:
        return jsonify({"status": "error", "message": "Document has no usable text"}), 400
    if field not in {"text", "text_md"}:
        return jsonify({
            "status": "error",
            "message": f"Cleanup preview cannot analyze source field {field}",
        }), 400

    is_email = doc.document_type == "email"
    if is_email:
        # Do not run web-article cleanup over email content.  The frontend
        # uses this explicit flag to explain why no portal-rule warning is
        # relevant, while keeping the normal split preview available.
        cleaned = {"text": before, "images": [], "portal": None}
        after = before
    else:
        cleaned = clean_article_text(before, doc.url or "")
        after = cleaned["text"]
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    remaining = Counter(after_lines)
    removed = []
    for line in before_lines:
        if remaining[line] > 0:
            remaining[line] -= 1
        elif line.strip():
            removed.append(line)

    if save:
        from library.document_images import replace_document_images
        from library.lenie_markdown import md_remove_markdown

        # Article preparation always establishes Markdown as the canonical
        # webpage body, including legacy rows where only text existed.
        if doc.document_type == "webpage":
            doc.text_md = after
            doc.text = md_remove_markdown(after)
            field = "text_md"
        else:
            setattr(doc, field, after)
        doc.document_length = len(after)
        doc.quality = None
        doc.entities_checked_at = None
        doc.ner_unavailable_at = None
        # Empty extraction from already-cleaned text must not clear the catalog.
        if cleaned["images"]:
            replace_document_images(session, doc.id, cleaned["images"])
        if cleaned.get("info_sources"):
            from library.information_provenance import refresh_rule_based_sources

            refresh_rule_based_sources(session, doc, cleaned["info_sources"])
        session.commit()

    return jsonify({
        "status": "success",
        "saved": save,
        "cleanup_available": not is_email,
        "cleanup_note": (
            "E-mail nie używa reguł portali. Powtarzalną stopkę można oznaczyć dla adresu nadawcy."
            if is_email else None
        ),
        "source_field": field,
        "portal": cleaned["portal"],
        "site_rules_file": _site_rules_file_status(),
        "before_length": len(before),
        "after_length": len(after),
        "before_line_count": len(before_lines),
        "after_line_count": len(after_lines),
        "removed_line_count": len(removed),
        "removed_lines_preview": removed[:20],
        "before_start_preview": before[:400],
        "before_end_preview": before[-700:],
        "start_preview": after[:400],
        "end_preview": after[-700:],
    })


def _document_head_tail(doc: Document) -> str:
    from library.chunk_llm_analysis import head_tail_excerpt

    return head_tail_excerpt(doc.text_md or doc.text or "")


@bp.route("/document/<int:doc_id>/extract_author", methods=["POST"])
def extract_document_author(doc_id: int):
    """Extract and save a byline without requiring an analysis run."""
    from library.article_metadata import extract_article_authors
    from library.author_service import set_document_authors

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    context_text = data.get("context_text")
    biography_text = data.get("biography_text")
    if context_text is not None and not isinstance(context_text, str):
        return jsonify({"status": "error", "message": "context_text must be a string"}), 400
    if biography_text is not None and not isinstance(biography_text, str):
        return jsonify({"status": "error", "message": "biography_text must be a string"}), 400

    names = [] if context_text else extract_article_authors(source_html(doc), doc.url or "")
    method = "html" if names else "llm"
    provenance = {}
    if not names:
        source_text = (context_text or _document_head_tail(doc)).strip()[:12000]
        if not source_text:
            return jsonify({"status": "error", "message": "Document has no text content"}), 400
        try:
            from library.chunk_llm_analysis import extract_author_info
            from library.document_analysis_service import DEFAULT_ANALYSIS_MODEL

            names = extract_author_info(source_text, DEFAULT_ANALYSIS_MODEL, provenance=provenance)
            method = "llm"
        except Exception:
            logger.exception("document author extraction failed for %d", doc_id)
            return jsonify({"status": "error", "message": "Author extraction failed"}), 500

    if not names:
        return jsonify({"status": "success", "byline": None, "byline_method": None})
    author_persons = set_document_authors(session, doc, names, method=method,
                                         prompt_version=provenance.get("author_extraction"))
    biography = None
    if biography_text and len(names) == 1:
        from library.author_biography import process_author_biography
        from library.document_analysis_service import DEFAULT_ANALYSIS_MODEL

        biography = process_author_biography(
            session, doc, biography_text.strip()[:12000], DEFAULT_ANALYSIS_MODEL,
        )
    session.commit()
    return jsonify({
        "status": "success", "byline": doc.byline,
        "byline_method": doc.byline_method, "author_persons": author_persons,
        "biography": biography,
    })


@bp.route("/document/<int:doc_id>/extract_publication_date", methods=["POST"])
def extract_document_publication_date(doc_id: int):
    """Extract and save publication date without requiring an analysis run."""
    from library.article_cleaner import resolve_relative_publication_date
    from library.article_metadata import extract_article_publication_date

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    context_text = data.get("context_text")
    if context_text is not None and not isinstance(context_text, str):
        return jsonify({"status": "error", "message": "context_text must be a string"}), 400

    relative_date = resolve_relative_publication_date(
        context_text or doc.text_md or doc.text or "",
        doc.ingested_at,
    )
    date_str = relative_date.isoformat() if relative_date else None
    provenance = {}
    method = "relative" if relative_date else "html"
    if not date_str and not context_text:
        date_str = extract_article_publication_date(source_html(doc), doc.url or "")
    if not date_str:
        method = "llm"
    if not date_str:
        source_text = (context_text or _document_head_tail(doc)).strip()[:12000]
        if not source_text:
            return jsonify({"status": "error", "message": "Document has no text content"}), 400
        try:
            from library.chunk_llm_analysis import extract_publication_date_info
            from library.document_analysis_service import DEFAULT_ANALYSIS_MODEL

            date_str = extract_publication_date_info(source_text, DEFAULT_ANALYSIS_MODEL, provenance=provenance)
            method = "llm"
        except Exception:
            logger.exception("document publication-date extraction failed for %d", doc_id)
            return jsonify({"status": "error", "message": "Publication date extraction failed"}), 500
    if not date_str:
        return jsonify({
            "status": "success",
            "published_on": None,
            "published_on_method": None,
            "message": "Nie udało się rozpoznać daty publikacji w metadanych ani treści dokumentu.",
        })
    try:
        doc.published_on = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({
            "status": "success",
            "published_on": None,
            "published_on_method": None,
            "message": f"Rozpoznana wartość nie jest poprawną datą: {date_str}",
        })
    doc.published_on_method = method
    set_output_version(doc, "publication_date_extraction", provenance.get("publication_date_extraction"))
    session.commit()
    return jsonify({
        "status": "success", "published_on": doc.published_on.isoformat(),
        "published_on_method": doc.published_on_method,
    })


@bp.route("/document/<int:doc_id>/promote_to_webpage", methods=["POST"])
def promote_document_to_webpage(doc_id: int):
    """Turn an existing ``link`` document into a ``webpage`` in place.

    Body: ``{"html": "<captured outerHTML>"}`` (optional). Without it the page
    is downloaded server-side, which fails for paywalled/login pages. The
    document id, feed-item links, collections and Tematy are preserved; the
    ``document_prepare`` job then fetches Markdown + runs LLM article
    extraction.
    """
    from library.document_promotion import PromotionError
    from library.document_service import DocumentService

    data = request.get_json(silent=True) or {}
    html = data.get("html") or ""
    if not isinstance(html, str):
        return jsonify({"status": "error", "message": "html must be a string"}), 400

    session = get_scoped_session()
    try:
        result = DocumentService(session).promote_link_to_webpage(doc_id, html=html)
    except PromotionError as exc:
        session.rollback()
        return jsonify({"status": "error", "reason": exc.reason, "message": str(exc)}), 409
    except ValueError:
        session.rollback()
        abort(404, f"Document {doc_id} not found")

    return jsonify({
        "status": "success",
        "document_id": result.document_id,
        "document_type": result.document_type,
        "processing_job_id": result.processing_job_id,
        "already_webpage": result.already_webpage,
    })


@bp.route("/document/<int:doc_id>/page_metadata_suggestions", methods=["GET"])
def page_metadata_suggestions(doc_id: int):
    """Read-only: what the page's HTML says for title/summary/byline/date/language.

    Never writes. Feeds the "Metadane ze strony" comparison in the article
    preparation panel so the reviewer can accept individual page values
    (their own summary otherwise stays authoritative). HTML-only — no LLM;
    "Znajdź autora"/"Znajdź datę" already cover the LLM route.
    """
    from library.article_cleaner import resolve_relative_publication_date
    from library.article_metadata import extract_article_authors, extract_article_publication_date
    from library.website.website_download_context import download_raw_html, webpage_raw_parse

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    raw_html = None
    source = "unavailable"
    stored_raw = source_html(doc)
    if stored_raw:
        raw_html, source = stored_raw, "raw_html_stored"
    elif doc.url:
        try:
            downloaded = download_raw_html(doc.url)
        except ValueError:
            downloaded = None
        if downloaded:
            raw_html, source = downloaded, "downloaded"

    suggestions: dict = {}
    if raw_html is not None:
        parsed = webpage_raw_parse(doc.url or "", raw_html)
        for field, value in (
            ("title", parsed.title), ("summary", parsed.summary), ("language", parsed.language),
        ):
            if value:
                suggestions[field] = {"value": value, "method": "html"}

        authors = extract_article_authors(raw_html, doc.url or "")
        if authors:
            suggestions["byline"] = {"value": ", ".join(authors), "method": "html"}

        date_str = extract_article_publication_date(raw_html, doc.url or "")
        method = "html"
        if not date_str:
            relative = resolve_relative_publication_date(parsed.text or "", doc.ingested_at)
            if relative:
                date_str, method = relative.isoformat(), "relative"
        if date_str:
            suggestions["published_on"] = {"value": date_str, "method": method}

    return jsonify({
        "status": "success",
        "url": doc.url,
        "source": source,
        "suggestions": suggestions,
        "stored": {
            "title": doc.title,
            "summary": doc.summary,
            "byline": doc.byline,
            "byline_method": doc.byline_method,
            "published_on": doc.published_on.isoformat() if doc.published_on else None,
            "published_on_method": doc.published_on_method,
            "language": doc.language,
        },
    })


@bp.route("/document/<int:doc_id>/extract_persons", methods=["POST"])
def extract_document_persons(doc_id: int):
    """Add people found in a reviewer-selected excerpt to the registry.

    Unlike a full entity refresh this endpoint is deliberately additive: it
    never removes entities already stored for the document.
    """
    from library.db.models import DocumentEntity
    from library.ner_client import (
        NERExtractionError, aggregate_entities_detailed, extract_entities_strict,
    )
    from library.person_registry import resolve_document_persons

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    context_text = data.get("context_text")
    if not isinstance(context_text, str) or not context_text.strip():
        return jsonify({"status": "error", "message": "context_text must be a non-empty string"}), 400
    context_text = context_text.strip()[:12000]

    try:
        grouped = aggregate_entities_detailed(
            extract_entities_strict(context_text), types=("persName",),
        )
    except NERExtractionError:
        logger.exception("selected person extraction failed for document %d", doc_id)
        return jsonify({"status": "error", "message": "Person extraction service is unavailable"}), 503

    found: list[str] = []
    for (entity_type, entity_text), details in grouped.items():
        found.append(entity_text)
        entity = session.scalars(select(DocumentEntity).where(
            DocumentEntity.document_id == doc_id,
            DocumentEntity.entity_type == entity_type,
            func.lower(DocumentEntity.entity_text) == entity_text.lower(),
        )).first()
        variants = list(dict.fromkeys(details.get("variants", [])))
        if entity is None:
            session.add(DocumentEntity(
                document_id=doc_id, entity_type=entity_type,
                entity_text=entity_text, mention_count=details.get("count", 1),
                variants=variants,
            ))
        else:
            entity.mention_count = max(entity.mention_count or 1, details.get("count", 1))
            entity.variants = list(dict.fromkeys([*(entity.variants or []), *variants]))

    if not found:
        return jsonify({"status": "success", "persons_found": [], "linked": [], "skipped": []})

    session.flush()
    resolution = resolve_document_persons(session, doc, context_text)
    session.commit()
    return jsonify({
        "status": "success", "persons_found": found,
        "linked": [
            {"mention": mention, "person": canonical, "confidence": confidence}
            for mention, canonical, confidence in resolution["linked"]
        ],
        "skipped": resolution["skipped"],
    })


def _latest_run_for_document(session, doc_id: int) -> DocumentAnalysisRun | None:
    """Newest run that is still current — superseded runs were replaced by a
    newer run of the same scope, so their chunk structure is stale."""
    return session.scalars(
        select(DocumentAnalysisRun)
        .where(
            DocumentAnalysisRun.document_id == doc_id,
            DocumentAnalysisRun.status != "superseded",
        )
        .order_by(DocumentAnalysisRun.created_at.desc())
    ).first()


def _chunk_based_chapters(run: DocumentAnalysisRun) -> list[dict]:
    """Fallback table of contents built from TEMAT chunk topics.

    Used when the document's text has no markdown H1/H2 headers — the case
    for YouTube/movie transcripts, which are split into topic chunks
    (transcript-mode analysis) instead of markdown-structured text.
    REKLAMA/SZUM chunks are excluded, same as the note-writing workflow.
    """
    temat_chunks = [c for c in sorted(run.chunks, key=lambda c: c.position) if c.type == "TEMAT"]
    return [
        {
            "position": i,
            "level": 1,
            "title": chunk.topic or f"Fragment {i}",
            "chunk_id": chunk.id,
            "length": len(chunk.corrected_text or chunk.original_text or ""),
        }
        for i, chunk in enumerate(temat_chunks, start=1)
    ]


# Document types that, by design, never get a chunk-analysis run (no
# rewrite/topic-splitting pipeline exists for them -- see
# obsidian_reimport_service.py's module docstring) and whose notes are
# usually short enough to have no markdown headers either. For these, "no
# headers and no run" means "this document was never meant to be chaptered",
# not "processing hasn't finished yet" -- unlike youtube/movie transcripts,
# where the same state means an analysis run just hasn't been created yet
# and a raw, unrewritten transcript dump would be a worse reader experience
# than the explicit error (see TestChaptersFallbackToChunks in
# test_document_analysis_book_mode.py, which pins that behavior).
# When SMS import lands (document_type="text_message", already a valid
# StalkerDocumentType but with no import/editor path yet), add it here too --
# SMS bodies are typically short, unheaded text with the same "never meant to
# be chaptered" shape as an Obsidian stub note.
_WHOLE_DOCUMENT_CHAPTER_TYPES = {"obsidian_note"}


def _whole_document_chapter(text: str) -> list[dict]:
    """Single reader chapter spanning the whole text.

    Fallback for _WHOLE_DOCUMENT_CHAPTER_TYPES documents with real text but
    neither markdown H1/H2 headers nor a chunk-analysis run. Without this,
    the reader had nothing to show and GET .../chapter/1 hard-failed with
    "Document has no detectable chapters", even though the document plainly
    has text (e.g. a short Obsidian note with no headers — see /read/9766).
    """
    return [{"position": 1, "level": 1, "title": "(całość)", "char_start": 0, "char_end": len(text), "length": len(text)}]


# Short articles read more naturally as one continuous page. Keep their
# detected markdown chapters for analysis/scoping, but collapse them in the
# reader API so headings remain visible without forcing extra navigation.
READER_COMPACT_MAX_WORDS = 1_000
READER_COMPACT_MAX_CHARS = 10_000


def _compact_reader_chapters(text: str, chapters: list[dict]) -> tuple[list[dict], bool]:
    """Return a single reader chapter for a short, multi-chapter article."""
    compact = (
        len(chapters) > 1
        and len(text) <= READER_COMPACT_MAX_CHARS
        and len(text.split()) <= READER_COMPACT_MAX_WORDS
    )
    if not compact:
        return chapters, False
    return [{
        "position": 1,
        "level": chapters[0]["level"],
        "title": "(całość)",
        "char_start": 0,
        "char_end": len(text),
        "length": len(text),
    }], True


@bp.route("/document/<int:doc_id>/chapters", methods=["GET"])
def document_chapters(doc_id: int):
    """Detect the document's table of contents.

    Prefers markdown H1/H2 headers (text_md, article-mode analysis). When
    none are found, falls back to TEMAT chunk topics from the latest
    analysis run — the only structure transcript-mode documents (YouTube/
    movie) have. Chapter positions can be passed as scope_chapter to
    POST /analyze_chunks or GET /split_preview to analyze a single chapter
    (markdown chapters only — chunk-based chapters aren't a valid scope there).
    """
    from library.document_analysis_service import _extract_text
    from library.text_functions import detect_chapters

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    # min_length=0: the reader's own _whole_document_chapter fallback below
    # is built for short-but-real text (e.g. a one-line Obsidian stub) —
    # the default >100-char floor would otherwise report it as "no text".
    text, field = _extract_text(doc, prefer_md=True, min_length=0)
    chapters = detect_chapters(text) if text else []
    source = "markdown" if chapters else "none"
    reader_compact = False
    if request.args.get("reader") == "1" and chapters:
        chapters, reader_compact = _compact_reader_chapters(text, chapters)

    run = _latest_run_for_document(session, doc_id)
    if not chapters and run:
        chapters = _chunk_based_chapters(run)
        if chapters:
            source = "chunks"

    if not chapters and text and doc.document_type in _WHOLE_DOCUMENT_CHAPTER_TYPES:
        chapters = _whole_document_chapter(text)
        source = "whole_document"

    if not text and source == "none":
        return jsonify({"status": "error", "message": "Document has no usable text"}), 400

    from library.country_gazetteer import slug_to_name

    tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
    country_slugs = [t[len("kraj-"):] for t in tags if t.startswith("kraj-")]
    countries = [{"slug": slug, "name_pl": slug_to_name(slug) or slug} for slug in country_slugs]
    _attach_country_notes(session, countries)
    thematic_tags = [t for t in tags if not t.startswith("kraj-")]

    # Document-level synthesis must come from a whole-document run — the
    # latest run may be chapter-scoped (run.scope = chapter title) and its
    # synthesis covers one chapter only (served by GET .../chapter/<pos>).
    doc_run = session.scalars(
        select(DocumentAnalysisRun)
        .where(
            DocumentAnalysisRun.document_id == doc_id,
            DocumentAnalysisRun.scope.is_(None),
            DocumentAnalysisRun.status != "superseded",
        )
        .order_by(DocumentAnalysisRun.created_at.desc())
    ).first()

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "document_type": doc.document_type,
        "title": doc.title,
        "byline": getattr(doc, "byline", None),
        "url": doc.url,
        "source_field": field,
        "text_length": len(text),
        "chapters": chapters,
        "chapter_source": source,
        "reader_compact": reader_compact,
        "countries": countries,
        "thematic_tags": thematic_tags,
        "synthesis": doc_run.synthesis if doc_run else None,
        "quality": getattr(doc, "quality", None),
        "published_on": doc.published_on.isoformat() if doc.published_on else None,
        "ingested_at": doc.ingested_at.isoformat() if doc.ingested_at else None,
        "obsidian_note_paths": doc.obsidian_note_paths or [],
    })


_WIKI_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def _wiki_link_targets(text: str) -> set[str]:
    """Distinct, lowercased note titles referenced by Obsidian [[Title]] links.

    Handles [[Title]], [[Title|Display]], [[Title#Heading]] and
    [[Title#Heading|Display]] -- the heading fragment (if any) is dropped,
    since resolution below only ever links to a document, not a specific
    heading within it.
    """
    targets = set()
    for m in _WIKI_LINK_RE.finditer(text):
        target = m.group(1).split("|", 1)[0].split("#", 1)[0].strip()
        if target:
            targets.add(target.lower())
    return targets


def _resolve_wiki_links(session, text: str) -> dict[str, int]:
    """Resolve [[Title]] wikilinks in chapter text to obsidian_note document ids.

    Resolved fresh on every call (GET /document/<id>/chapter/<pos>), not
    written into text_md at import time -- a link to a note created (or
    renamed) after the linking note was last imported still resolves
    without needing to re-touch/re-import the linking note itself, which a
    write-once-at-import approach could never guarantee (import order is
    unconstrained).

    Case-insensitive exact match against Document.title, scoped to
    obsidian_note (the only document type imported with Obsidian's own
    filename-as-title convention -- see obsidian_reimport_service.py).
    A title shared by more than one note is deliberately left unresolved
    rather than guessing which one was meant -- same 0/1/N discipline as
    publisher_registry.py / search/name_resolution.py elsewhere in this
    codebase. The returned dict only contains resolved (cardinality-1)
    targets; a missing key means "render as plain text".
    """
    targets = _wiki_link_targets(text)
    if not targets:
        return {}
    rows = session.query(Document.id, Document.title).filter(
        Document.document_type == "obsidian_note",
        func.lower(Document.title).in_(targets),
    ).all()
    matches: dict[str, list[int]] = {}
    for doc_id, title in rows:
        matches.setdefault(title.lower(), []).append(doc_id)
    return {title: ids[0] for title, ids in matches.items() if len(ids) == 1}


def _resolve_chapter_text(
    session, doc, position: int, *, compact_reader: bool = False,
    chunk_obsidian_notes: list[str] | None = None,
) -> tuple[tuple[str, str, int] | None, str | None]:
    """Resolve one reader chapter to ((text, title, chapter_total), None).

    Positions are 1-based and match GET /document/<id>/chapters — markdown
    H1/H2 chapters when the text has them, otherwise the TEMAT-chunk fallback
    (see _chunk_based_chapters), otherwise the whole text as one chapter
    (see _whole_document_chapter — the common case for short Obsidian notes,
    which have neither headers nor a chunk-analysis run). On a bad position
    or a genuinely textless document returns (None, user-facing error
    message) — a plain value, not an exception, so no exception detail can
    leak into the HTTP response.

    ``chunk_obsidian_notes``, if passed, is extended in place with the
    resolved chunk's ``obsidian_note_paths`` — only meaningful in the
    chunk-based-fallback branch (transcript documents with no markdown
    headers). Markdown-chapter documents with their own chapter-scoped
    analysis run get their chapter-level notes aggregated separately by the
    caller (document_chapter()), from that run's chunks.
    """
    from library.document_analysis_service import _extract_text
    from library.text_functions import detect_chapters

    # min_length=0: see the matching comment in document_chapters() above.
    text, _field = _extract_text(doc, prefer_md=True, min_length=0)
    md_chapters = detect_chapters(text) if text else []

    if md_chapters:
        if compact_reader:
            md_chapters, _reader_compact = _compact_reader_chapters(text, md_chapters)
        chapter_total = len(md_chapters)
        match = next((c for c in md_chapters if c["position"] == position), None)
        if match is None:
            return None, f"position {position} out of range (1..{chapter_total})"
        return (text[match["char_start"]:match["char_end"]].strip(), match["title"], chapter_total), None

    run = _latest_run_for_document(session, doc.id)
    chunk_chapters = _chunk_based_chapters(run) if run else []
    if not chunk_chapters and text and doc.document_type in _WHOLE_DOCUMENT_CHAPTER_TYPES:
        chunk_chapters = _whole_document_chapter(text)
    if not chunk_chapters:
        return None, "Document has no detectable chapters (no H1/H2 headers, no chunk analysis run)"

    if chunk_chapters[0].get("chunk_id") is None:
        # _whole_document_chapter's synthetic entry -- no DocumentChunk to look up.
        match = chunk_chapters[0]
        if match["position"] != position:
            return None, f"position {position} out of range (1..1)"
        return (text[match["char_start"]:match["char_end"]].strip(), match["title"], 1), None

    chapter_total = len(chunk_chapters)
    match = next((c for c in chunk_chapters if c["position"] == position), None)
    if match is None:
        return None, f"scope_chapter {position} out of range (1..{chapter_total})"

    chunk = next(c for c in run.chunks if c.id == match["chunk_id"])
    if chunk_obsidian_notes is not None:
        chunk_obsidian_notes.extend(chunk.obsidian_note_paths or [])
    return (chunk.corrected_text or chunk.original_text or "", match["title"], chapter_total), None


@bp.route("/document/<int:doc_id>/chapter/<int:position>", methods=["GET"])
def document_chapter(doc_id: int, position: int):
    """Return one chapter's text for the reader view (/read/:id).

    Positions are 1-based and match GET /document/<id>/chapters — either
    markdown-header chapters or, as a fallback, TEMAT-chunk chapters (see
    _chunk_based_chapters).
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    chunk_obsidian_notes: list[str] = []
    resolved, error = _resolve_chapter_text(
        session, doc, position, compact_reader=request.args.get("reader") == "1",
        chunk_obsidian_notes=chunk_obsidian_notes,
    )
    if resolved is None:
        return jsonify({"status": "error", "message": error}), 400
    chapter_text, title, chapter_total = resolved

    # footnotes extracted out of the text (library/references.py) — the reader
    # renders them as a "Przypisy" section at the end of the chapter
    from library.db.models import DocumentReference

    reference_query = session.query(DocumentReference).filter(
        DocumentReference.document_id == doc_id,
    )
    if chapter_total > 1:
        reference_query = reference_query.filter(DocumentReference.chapter_position == position)
    references = [
        {"marker": r.marker, "text": r.ref_text, "url": r.url}
        for r in reference_query.order_by(DocumentReference.id).all()
    ]

    # Images from two sources (library/document_images.py): storage_key rows
    # (book PDF illustrations, library/book_pdf_import.py) and url rows
    # (externally hosted images kept alongside their [imgN] marker — web
    # articles via library/article_cleaner.py, Gmail via
    # web_chrome_extension/popup.js).
    from library.config_loader import load_config
    from library.db.models import DocumentImage
    from library.storage import storage_from_config

    image_query = session.query(DocumentImage).filter(
        DocumentImage.document_id == doc_id,
        (DocumentImage.storage_key.is_not(None) | DocumentImage.url.is_not(None)),
    )
    image_rows = image_query.order_by(DocumentImage.page_number, DocumentImage.position, DocumentImage.id).all()
    if chapter_total > 1:
        # PDF rows are explicitly assigned to a chapter on import. URL rows
        # (web articles and Gmail) have no stored chapter position; their
        # [imgN] marker is the authoritative placement signal instead.
        image_rows = [
            img for img in image_rows
            if (
                (img.storage_key and img.chapter_position == position)
                or (img.url and img.position is not None and f"[img{img.position}]" in chapter_text)
            )
        ]
    storage = storage_from_config(load_config())
    images = [
        {
            "position": img.position,
            "url": storage.presigned_get_url(img.storage_key) if img.storage_key else img.url,
            "caption_text": img.caption_text,
            "alt_text": img.alt_text,
            "page_number": img.page_number,
            "inline": img.position is not None and f"[img{img.position}]" in chapter_text,
        }
        for img in image_rows
    ]

    # A run analysed with scope_chapter=position sets run.scope to the chapter
    # title (see document_analysis_service.create_run) — if one exists, its
    # synthesis is chapter-specific and takes priority over the whole-document
    # synthesis the reader already has from GET /document/<id>/chapters.
    chapter_run = session.scalars(
        select(DocumentAnalysisRun)
        .where(
            DocumentAnalysisRun.document_id == doc_id,
            DocumentAnalysisRun.scope == title,
            DocumentAnalysisRun.status != "superseded",
        )
        .order_by(DocumentAnalysisRun.created_at.desc())
    ).first()

    # Book chapters analysed as their own scope (chapter_run above) carry their
    # own DocumentChunk rows, separate from the whole-document chunk fallback
    # chunk_obsidian_notes already covers -- aggregate notes written from any
    # of that run's chunks too (union, order-preserving, no duplicates).
    if chapter_run is not None:
        for run_chunk in chapter_run.chunks:
            for note_path in (run_chunk.obsidian_note_paths or []):
                if note_path not in chunk_obsidian_notes:
                    chunk_obsidian_notes.append(note_path)

    wiki_links = _resolve_wiki_links(session, chapter_text)

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "position": position,
        "title": title,
        "text": chapter_text,
        "is_private": doc.is_private,
        "chapter_total": chapter_total,
        "references": references,
        "images": images,
        "wiki_links": wiki_links,
        "synthesis_chapter": chapter_run.synthesis if chapter_run else None,
        "chapter_obsidian_note_paths": chunk_obsidian_notes,
        "prev": position - 1 if position > 1 else None,
        "next": position + 1 if position < chapter_total else None,
    })


@bp.route("/document/<int:doc_id>/obsidian_notes", methods=["GET"])
def document_obsidian_notes(doc_id: int):
    """Return imported Obsidian notes attached to a document or its chapter.

    ``obsidian_note_paths`` records the vault-relative path written by the
    note workflow.  The reimporter uses the same path as a stable
    ``obsidian://`` document URL, so this endpoint never reads the vault and
    can only expose notes that are both attached to this document and already
    imported into Lenie.
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    paths = list(doc.obsidian_note_paths or [])
    chapter = request.args.get("chapter", type=int)
    if chapter is not None:
        chapter_paths: list[str] = []
        resolved, error = _resolve_chapter_text(session, doc, chapter, chunk_obsidian_notes=chapter_paths)
        if resolved is None:
            return jsonify({"status": "error", "message": error}), 400
        _chapter_text, chapter_title, _chapter_total = resolved
        chapter_run = session.scalars(
            select(DocumentAnalysisRun)
            .where(
                DocumentAnalysisRun.document_id == doc_id,
                DocumentAnalysisRun.scope == chapter_title,
                DocumentAnalysisRun.status != "superseded",
            )
            .order_by(DocumentAnalysisRun.created_at.desc())
        ).first()
        if chapter_run is not None:
            for run_chunk in chapter_run.chunks:
                chapter_paths.extend(run_chunk.obsidian_note_paths or [])
        paths.extend(chapter_paths)

    paths = list(dict.fromkeys(path for path in paths if path))
    if not paths:
        return jsonify({"status": "success", "notes": []})

    # obsidian_note_paths entries are not consistently vault-root-relative —
    # older data omits the `02-wiedza/` prefix the reimporter's Document.url
    # always carries (the OBSIDIAN_SYNC_SUBFOLDERS folders). Try both
    # forms so a note saved before this was standardized still resolves.
    def _url_candidates(path: str) -> list[str]:
        candidates = [f"obsidian://{path}"]
        if not path.startswith("02-wiedza/"):
            candidates.append(f"obsidian://02-wiedza/{path}")
        return candidates

    all_urls = [url for path in paths for url in _url_candidates(path)]
    imported = session.query(Document).filter(
        Document.document_type == "obsidian_note", Document.url.in_(all_urls),
    ).all()
    by_url = {note.url: note for note in imported}
    notes = []
    for path in paths:
        note = next((by_url[url] for url in _url_candidates(path) if url in by_url), None)
        if note is not None:
            note_text = note.text_md or note.text or ""
            notes.append({
                "path": path,
                "id": note.id,
                "title": note.title,
                "text": note_text,
                # The note's own [[Title]] wikilinks (e.g. "Bliski Wschód..."
                # linking to "Sudan") need resolving too -- the reader's
                # right-panel preview renders this text with the same
                # markdown renderer as chapter text, and without this it
                # showed every link as "not imported" even when the target
                # note existed, because only the viewed document's own
                # chapter text carried resolved wiki_links.
                "wiki_links": _resolve_wiki_links(session, note_text),
            })
    return jsonify({"status": "success", "notes": notes})


@bp.route("/document/<int:doc_id>/obsidian_note", methods=["GET"])
def document_obsidian_note_by_id(doc_id: int):
    """Return one imported Obsidian note's content by its own document id.

    Distinct from document_obsidian_notes() above (which resolves notes
    linked to a *host* document/chapter): this is the fetch used when the
    reader's Obsidian panel follows a [[wikilink]] to another note and needs
    to load it *in place* -- browsing the vault of imported notes without
    navigating the reader away from the article currently open on the left.
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None or doc.document_type != "obsidian_note":
        abort(404, f"Obsidian note {doc_id} not found")

    note_text = doc.text_md or doc.text or ""
    path = (doc.url or "").removeprefix("obsidian://")
    return jsonify({
        "status": "success",
        "note": {
            "path": path,
            "id": doc.id,
            "title": doc.title,
            "text": note_text,
            "wiki_links": _resolve_wiki_links(session, note_text),
        },
    })


@bp.route("/document/<int:doc_id>/images", methods=["GET"])
def document_images(doc_id: int):
    """Full list of a document's images — storage-backed (book PDF illustrations)
    and/or url-sourced (webpage/link, article_cleaner.py's document_images).

    Same item shape as the "images" field of GET /document/<id>/chapter/<pos>,
    minus "inline" (no single chapter's text to check markers against here),
    plus "is_local": True when the image was pulled from ObjectStorage
    (storage_key set) rather than left at its original remote URL.
    Diagnostic/editor use — the reader itself only ever calls the per-chapter
    endpoint above.
    """
    from library.config_loader import load_config
    from library.db.models import DocumentImage
    from library.storage import storage_from_config

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    storage = storage_from_config(load_config())
    images = session.query(DocumentImage).filter(
        DocumentImage.document_id == doc_id,
        (DocumentImage.storage_key.is_not(None) | DocumentImage.url.is_not(None)),
    ).order_by(DocumentImage.page_number, DocumentImage.id).all()

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "images": [
            {
                "id": img.id,
                "position": img.position,
                "url": storage.presigned_get_url(img.storage_key) if img.storage_key else img.url,
                "source_url": img.url,
                "caption_text": img.caption_text,
                "alt_text": img.alt_text,
                "page_number": img.page_number,
                "chapter_position": img.chapter_position,
                "is_local": img.storage_key is not None,
            }
            for img in images
        ],
    })


@bp.route("/document/<int:doc_id>/images/download", methods=["POST"])
def document_images_download(doc_id: int):
    """Copy a webpage's external images into object storage (MinIO).

    Body (optional JSON): {"image_ids": [..]} — one or several images; without
    it every image of the document that has no stored copy yet is downloaded.
    Response: {"results": [{id, status: stored|already_stored|error, message?}]}.
    """
    from library.config_loader import load_config
    from library.document_image_download import download_document_images
    from library.storage import storage_from_config

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    payload = request.get_json(silent=True) or {}
    image_ids = payload.get("image_ids")
    if image_ids is not None:
        if not isinstance(image_ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in image_ids):
            return jsonify({"status": "error", "message": "image_ids must be a list of integers"}), 400

    storage = storage_from_config(load_config())
    results = download_document_images(session, storage, doc_id, image_ids)
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "stored": sum(1 for r in results if r["status"] == "stored"),
        "failed": sum(1 for r in results if r["status"] == "error"),
        "results": results,
    })


def _attach_country_notes(session, countries: list[dict]) -> None:
    """Add ``note_document_id`` (the country's Obsidian note) so the reader can preview it."""
    from library.organization_location import country_note_ids

    notes = country_note_ids(session, [country["slug"] for country in countries])
    for country in countries:
        if country["slug"] in notes:
            country["note_document_id"] = notes[country["slug"]]


@bp.route("/document/<int:doc_id>/chapter/<int:position>/entities", methods=["GET"])
def document_chapter_entities(doc_id: int, position: int):
    """NER entities + country tags scoped to one chapter of the document.

    The expensive document-level verification (geocoder, Wikidata, LLM) is
    reused as-is — this endpoint only attributes the already-verified entities
    to the chapter by matching their surface variants in the chapter's text
    (entity_service.filter_entities_to_text). Each kept entity carries
    chapter_variants with only the variants actually matched in this chapter.
    The endpoint also intersects the document's kraj-* tags with countries the
    gazetteer finds in the chapter. The reader sidebar uses it so a long video's
    map/persons/places reflect the chapter being read instead of the whole
    material.
    """
    from library.country_adjectives import detect_country_adjectives
    from library.country_gazetteer import detect_countries
    from library.entity_service import (
        apply_channel_glossary_text,
        filter_entities_to_text,
        get_document_entities,
    )

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    resolved, error = _resolve_chapter_text(
        session, doc, position, compact_reader=request.args.get("reader") == "1",
    )
    if resolved is None:
        return jsonify({"status": "error", "message": error}), 400
    chapter_text, title, chapter_total = resolved

    entities = filter_entities_to_text(get_document_entities(session, doc_id), chapter_text)

    doc_tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
    doc_country_slugs = {t[len("kraj-"):] for t in doc_tags if t.startswith("kraj-")}
    countries = [
        {"slug": c.slug, "name_pl": c.name_pl}
        for c in detect_countries(apply_channel_glossary_text(session, doc_id, chapter_text))
        if c.slug in doc_country_slugs
    ]

    _attach_country_notes(session, countries)
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "position": position,
        "title": title,
        "chapter_total": chapter_total,
        "entities": entities,
        "countries": countries,
        "country_adjectives": detect_country_adjectives(chapter_text),
        "entities_checked_at": doc.entities_checked_at.isoformat() if doc.entities_checked_at else None,
    })


@bp.route("/document/<int:doc_id>/events", methods=["GET"])
def document_events(doc_id: int):
    """Return stored timeline events ordered chronologically, with undated rows last."""
    from library.db.models import DocumentEvent

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    query = session.query(DocumentEvent).filter(DocumentEvent.document_id == doc_id)
    # Dismissed proposals are hidden; ``include_ignored=1`` lists them too (the panel's "Zignorowane" section).
    if request.args.get("include_ignored") not in ("1", "true", "yes"):
        query = query.filter(DocumentEvent.ignored_at.is_(None))
    chapter_filter = request.args.get("chapter_position", type=int)
    if chapter_filter is not None:
        query = query.filter(DocumentEvent.chapter_position == chapter_filter)
    rows = (
        query
        .order_by(
            DocumentEvent.sort_year.asc().nullslast(),
            DocumentEvent.event_date.asc().nullslast(),
            DocumentEvent.id.asc(),
        )
        .all()
    )
    promoted = _promoted_world_events(session, [row.id for row in rows])
    sources = _registry_sources(session, doc, chapter_filter)
    matched_sources = _match_timeline_sources(doc.text or "", rows, sources, promoted)
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "enrichment_run_at": doc.enrichment_run_at.isoformat() if doc.enrichment_run_at else None,
        "title": doc.title,
        "published_on": doc.published_on.isoformat() if doc.published_on else None,
        "events": [
            {**_event_to_dict(row), "sort_year": row.sort_year, "world_events": promoted.get(row.id, []),
             "context": _event_context(doc, row)}
            for row in rows
        ],
        "registry_sources": [source for source in sources if source["id"] not in matched_sources],
    })


def _event_context(doc, row) -> str:
    from library.document_event_review import chapter_of, quote_context

    return quote_context(chapter_of(doc.text or doc.text_md or "", row.chapter_position)[1], row.anchor_quote)


def _registry_sources(session, doc, chapter_position: int | None) -> list[dict]:
    """Registry events that cite this document without a timeline entry behind them.

    The chapter skill and ``POST /geo_events/<id>/sources`` record a document passage (``anchor_quote``) with no
    ``document_events`` row, so the timeline panel cannot see them through ``document_event_id``. With
    ``chapter_position`` only the passages that occur in that chapter are kept; a chapter that cannot be resolved
    yields none rather than a wrong guess.
    """
    from library.db.models import GeoEvent, GeoEventSource

    rows = session.execute(
        select(GeoEventSource, GeoEvent)
        .join(GeoEvent, GeoEvent.id == GeoEventSource.event_id)
        .where(GeoEventSource.document_id == doc.id, GeoEventSource.document_event_id.is_(None))
        .order_by(GeoEvent.id, GeoEventSource.id)
    ).all()
    if not rows:
        return []
    chapter_text = None
    if chapter_position is not None:
        chapter_text = _fold_whitespace(_editor_chapter_body(doc.text or "", chapter_position))
        if not chapter_text:
            return []
    return [
        {
            "id": source.id,
            "anchor_quote": source.anchor_quote,
            "stance": source.stance,
            "event": {
                "id": event.id,
                "title": event.title,
                "status": event.status,
                "event_date": event.event_date.isoformat() if event.event_date else None,
                "date_precision": event.date_precision,
                "event_date_end": event.event_date_end.isoformat() if event.event_date_end else None,
            },
        }
        for source, event in rows
        if chapter_text is None or _fold_whitespace(source.anchor_quote) in chapter_text
    ]


def _match_timeline_sources(text: str, rows, sources: list[dict], promoted: dict[int, list[dict]]) -> set[int]:
    """Show an unlinked registry source inline when its passage and timeline entry are unambiguous."""
    from library.geo_event_source_anchor import locate_quote, same_passage

    rows_by_quote = {}
    for row in rows:
        quote = _fold_whitespace(row.anchor_quote)
        if quote:
            rows_by_quote.setdefault(quote, []).append(row)
    sources_by_quote = {
        quote: [source for source in sources if same_passage(source["anchor_quote"], quote)] for quote in rows_by_quote
    }
    # A long source may cover the quotes of several entries; which one it backs is then unknown.
    hits = Counter(source["id"] for candidates in sources_by_quote.values() for source in candidates)

    folded_text = _fold_whitespace(text)
    matched = set()
    for quote, candidates in sources_by_quote.items():
        timeline = rows_by_quote[quote]
        if len(candidates) != 1 or hits[candidates[0]["id"]] != 1 or len(timeline) != 1 or folded_text.count(quote) != 1:
            continue
        row, source = timeline[0], candidates[0]
        event = source["event"]
        if row.ignored_at or promoted.get(row.id) or source["stance"] != "supports" or event["status"] != "confirmed":
            continue
        position, _ = locate_quote(text, source["anchor_quote"])
        if position is None or position != row.chapter_position:
            continue
        if (
            row.event_date is None
            or row.event_date.isoformat() != event["event_date"]
            or row.date_precision != event["date_precision"]
        ):
            continue
        if row.event_date_end or event["event_date_end"]:
            period_end = row.event_date
            if row.date_precision == "year":
                period_end = period_end.replace(month=12, day=31)
            elif row.date_precision == "month":
                period_end = period_end.replace(day=monthrange(period_end.year, period_end.month)[1])
            if (row.event_date_end or period_end).isoformat() != (event["event_date_end"] or period_end.isoformat()):
                continue
        promoted[row.id] = [{"id": event["id"], "title": event["title"]}]
        matched.add(source["id"])
    return matched


def _editor_chapter_body(text: str, position: int) -> str:
    """Body of one ``##`` chapter numbered like ``/ner/:id`` does (preamble = 0); empty when there is none."""
    from library.transcript_chapter_boundaries import parse_sections

    number = 0
    for section in parse_sections(text):
        if section.heading:
            number += 1
        elif not section.body:
            continue
        if number == position:
            return section.body
    return ""


def _fold_whitespace(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def _promoted_world_events(session, document_event_ids: list[int]) -> dict[int, list[dict]]:
    """Registry events (``geo_events``) each timeline entry was already promoted to or attached to."""
    from library.db.models import GeoEvent, GeoEventSource

    if not document_event_ids:
        return {}
    rows = session.execute(
        select(GeoEventSource.document_event_id, GeoEvent.id, GeoEvent.title)
        .join(GeoEvent, GeoEvent.id == GeoEventSource.event_id)
        .where(GeoEventSource.document_event_id.in_(document_event_ids))
        .order_by(GeoEvent.id)
    ).all()
    result: dict[int, list[dict]] = {}
    for document_event_id, event_id, title in rows:
        result.setdefault(document_event_id, []).append({"id": event_id, "title": title})
    return result


def _event_to_dict(row) -> dict:
    return {
        "id": row.id,
        "date_text": row.date_text,
        "event_date": row.event_date.isoformat() if row.event_date else None,
        "event_date_end": row.event_date_end.isoformat() if row.event_date_end else None,
        "date_precision": row.date_precision,
        "description": row.description,
        "anchor_quote": row.anchor_quote,
        "chapter_position": row.chapter_position,
        "ignored": getattr(row, "ignored_at", None) is not None,
        "review_requested": getattr(row, "review_requested_at", None) is not None,
        "review_comment": getattr(row, "review_comment", None),
        "prompt_version": getattr(row, "prompt_version", None),
    }


@bp.route("/document/<int:doc_id>/chapter/<int:position>/detect_events", methods=["POST"])
def document_chapter_detect_events(doc_id: int, position: int):
    """Detect dated events in ONE chapter and store them as proposals (``document_events``).

    Replaces the stored events of that chapter only. Body: optional ``{"model": "...", "knowledge": true}``; the
    default model is the model of the document's latest analysis run, else the timeline default. ``knowledge`` lets
    the model supply the year of a historical event the text only names ("Monachium 38"): such a proposal says so
    in its description. Meant for a model that knows history (a frontier model).
    """
    from library.timeline_events import KEPT_EVENTS_MESSAGE, events_run_succeeded, refresh_document_events

    data = request.get_json(silent=True) or {}
    model = data.get("model")
    if model is not None and not isinstance(model, str):
        return jsonify({"status": "error", "message": "model must be a string"}), 400
    knowledge = data.get("knowledge", False)
    if not isinstance(knowledge, bool):
        return jsonify({"status": "error", "message": "knowledge must be a boolean"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    if not model:
        from library.chapter_analysis_model import default_model
        model = default_model(session)

    try:
        result = refresh_document_events(
            session, doc, model or None, chapter_position=position, editor_numbering=True, knowledge=knowledge,
        )
        succeeded = events_run_succeeded(result)
        record_combined_checks(doc, position, {"events": succeeded})
        session.commit()
    except ValueError:
        session.rollback()
        logger.info("chapter event detection refused for document %s chapter %s", doc_id, position, exc_info=True)
        return jsonify({"status": "error", "message": "Chapter not found or document has no usable text"}), 400
    except Exception:
        session.rollback()
        logger.exception("chapter event detection failed for document %s chapter %s", doc_id, position)
        return jsonify({"status": "error", "message": "Event detection failed"}), 500

    if result.get("kept_previous"):
        return jsonify({"status": "error", "message": KEPT_EVENTS_MESSAGE}), 422

    rows = result.pop("rows", [])
    report = (result.get("chapters") or [{}])[0]
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "chapter_position": position,
        "model": result.get("model"),
        "events": [{**_event_to_dict(row), "world_events": []} for row in rows],
        "rejected_without_quote": report.get("rejected_without_quote", 0),
        "rejected_without_date": report.get("rejected_without_date", 0),
        "knowledge_dates": report.get("knowledge_dates", 0),
        "publications_as_sources": report.get("publications", 0),
        "skipped_ignored": result.get("skipped_ignored", 0),
        "publication_sources": result.get("publication_names", []),
        "invalid_json": report.get("invalid_json", 0),
        "analysis_incomplete": not succeeded,
    })


@bp.route("/chapter_analysis/model", methods=["GET"])
def get_chapter_analysis_model():
    """Models offered for the per-chapter analyses (tone, period, events) with prices, and the one in effect."""
    from library import chapter_analysis_model as cam
    from library.llm_model_registry import selectable_models

    session = get_scoped_session()
    stage = request.args.get("stage")
    return jsonify({
        "status": "success",
        "default_model": cam.default_model(session, stage),
        "saved": cam.has_saved_choice(session, stage),
        "models": selectable_models(cam.TASK),
    })


@bp.route("/chapter_analysis/model", methods=["PUT"])
def put_chapter_analysis_model():
    """Set the household default model (``{"model": id}``); ``{"model": null}`` restores the built-in default."""
    from library import app_settings
    from library import chapter_analysis_model as cam
    from library.llm_model_registry import is_selectable

    body = request.get_json(silent=True) or {}
    if "model" not in body:
        return jsonify({"status": "error", "message": "model is required"}), 400
    model = body["model"]
    if model is not None and (not isinstance(model, str) or not is_selectable(model, cam.TASK)):
        return jsonify({"status": "error", "message": "Model is not available"}), 400
    session = get_scoped_session()
    stage = request.args.get("stage")
    app_settings.set_setting(session, cam.setting_key(stage), model)
    return jsonify({
        "status": "success", "default_model": cam.default_model(session, stage), "saved": model is not None,
    })


def _detect_chapter_stage(doc_id: int, position: int, stage: str):
    """Shared body of the one-chapter tone / period classification (``stage`` = ``tones`` | ``time_periods``).

    Body: optional ``{"model": id}`` from the ``chapter_analysis`` allowlist; without it the household default.
    Replaces the stored result of THAT chapter only, and keeps the previous one when the model's answer was unusable.
    """
    from openai import APIConnectionError, APITimeoutError

    from library import chapter_analysis_model as cam
    from library.chapter_fragments import resolve_chapter_scope
    from library.llm_model_registry import is_selectable

    data = request.get_json(silent=True) or {}
    model = data.get("model")
    if model is not None and not isinstance(model, str):
        return jsonify({"status": "error", "message": "model must be a string"}), 400
    if model and not is_selectable(model, cam.TASK):
        return jsonify({"status": "error", "message": "Model is not available"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    model = model or cam.default_model(session, "tone" if stage == "tones" else None)
    # `/ner/:id` numbers chapters its own way (preamble = 0) and says so with `numbering: "editor"`; the reader
    # (default) uses detect_chapters() numbers, where an article without ## headings is one whole-document row.
    editor_numbering = data.get("numbering") == "editor"
    scope = position if editor_numbering else resolve_chapter_scope(doc, position)

    try:
        if stage == "tones":
            from library.tones import refresh_document_tones
            result = refresh_document_tones(
                session, doc, model, chapter_position=scope, keep_previous_on_failure=True,
                editor_numbering=editor_numbering,
            )
        else:
            from library.time_periods import refresh_document_periods
            result = refresh_document_periods(
                session, doc, model, chapter_position=scope, keep_previous_on_failure=True,
                editor_numbering=editor_numbering,
            )
        unreadable = any(report.get("invalid_json") for report in result.get("chapters") or [])
        succeeded = not result.get("kept_previous") and not unreadable
        if editor_numbering:
            record_combined_checks(doc, position, {stage: succeeded})
        elif succeeded:
            clear_combined_retry(doc, stage, 0 if scope is None else scope)
        session.commit()
    except ValueError:
        session.rollback()
        logger.info("chapter %s refused for document %s chapter %s", stage, doc_id, position, exc_info=True)
        return jsonify({"status": "error", "message": "Chapter not found or document has no usable text"}), 400
    except (APIConnectionError, APITimeoutError):
        session.rollback()
        logger.exception("chapter %s: LLM provider unreachable for document %s chapter %s", stage, doc_id, position)
        return jsonify({
            "status": "error",
            "message": "LLM provider unreachable (connection error); try again in a moment",
        }), 502
    except Exception:
        session.rollback()
        logger.exception("chapter %s failed for document %s chapter %s", stage, doc_id, position)
        return jsonify({"status": "error", "message": "Chapter analysis failed"}), 500

    result.pop("rows", None)
    report = (result.get("chapters") or [{}])[0]
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "chapter_position": position,
        "model": result.get("model"),
        stage: result.get("tones" if stage == "tones" else "periods", []),
        "kept_previous": bool(result.get("kept_previous")),
        "analysis_incomplete": not succeeded,
        "report": {key: value for key, value in report.items() if key not in ("chapter_title", "usage_log_ids")},
    })


@bp.route("/document/<int:doc_id>/chapter/<int:position>/detect_tone", methods=["POST"])
def document_chapter_detect_tone(doc_id: int, position: int):
    """Classify the emotional tone and register of ONE chapter (the whole chapter, in fragments)."""
    return _detect_chapter_stage(doc_id, position, "tones")


@bp.route("/document/<int:doc_id>/chapter/<int:position>/detect_time_period", methods=["POST"])
def document_chapter_detect_time_period(doc_id: int, position: int):
    """Classify the historical period(s) ONE chapter is about (the whole chapter, in fragments)."""
    return _detect_chapter_stage(doc_id, position, "time_periods")


@bp.route("/document/<int:doc_id>/chapter/<int:position>/analyse_all", methods=["POST"])
def document_chapter_analyse_all(doc_id: int, position: int):
    """Run all five document analyses for one NER editor chapter."""
    from flask import g

    from library.chapter_analysis_model import default_model
    from library.combined_chapter_analysis import analyse_chapter
    from library.document_busy import DocumentBusy, busy_response, claim_document

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    try:
        with claim_document(doc_id, "analiza dokumentu"):
            model = default_model(session)
            if model is None:
                return jsonify(status="error", message="Brak dostępnego modelu do analizy rozdziałów."), 503
            user_id = getattr(getattr(g, "auth", None), "user_id", None)
            result = analyse_chapter(session, doc, position, model, user_id=user_id)
            session.commit()
    except DocumentBusy as busy:
        body, status = busy_response(busy)
        return jsonify(body), status
    except ValueError:
        session.rollback()
        logger.info("combined analysis refused for document %s chapter %s", doc_id, position, exc_info=True)
        return jsonify(status="error", message="Nie można przeanalizować tego rozdziału."), 400
    except Exception:
        session.rollback()
        logger.exception("combined analysis failed for document %s chapter %s", doc_id, position)
        return jsonify(status="error", message="Analiza rozdziału nie powiodła się."), 500
    return jsonify(status="success", **result)


@bp.route("/document/<int:doc_id>/time_periods", methods=["GET"])
def document_time_periods(doc_id: int):
    """Return stored time periods, whole-document rows first, then chapter by chapter."""
    from library.db.models import DocumentTimePeriod

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    rows = (
        session.query(DocumentTimePeriod)
        .filter(DocumentTimePeriod.document_id == doc_id)
        .order_by(
            DocumentTimePeriod.chapter_position.asc().nullsfirst(),
            DocumentTimePeriod.position.asc(),
            DocumentTimePeriod.id.asc(),
        )
        .all()
    )
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "enrichment_run_at": doc.enrichment_run_at.isoformat() if doc.enrichment_run_at else None,
        "time_periods": [
            {
                "chapter_position": row.chapter_position,
                "position": row.position,
                "subject_period_label": row.subject_period_label,
                "subject_period_start_year": row.subject_period_start_year,
                "subject_period_end_year": row.subject_period_end_year,
                "confidence": row.confidence,
                "evidence": row.evidence,
                "prompt_version": getattr(row, "prompt_version", None),
            }
            for row in rows
        ],
    })


@bp.route("/document/<int:doc_id>/tones", methods=["GET"])
def document_tones(doc_id: int):
    """Return stored chapter tones, whole-document rows first, then chapter by chapter."""
    from library.db.models import DocumentTone

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    rows = (
        session.query(DocumentTone)
        .filter(DocumentTone.document_id == doc_id)
        .order_by(
            DocumentTone.chapter_position.asc().nullsfirst(),
            DocumentTone.id.asc(),
        )
        .all()
    )
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "enrichment_run_at": doc.enrichment_run_at.isoformat() if doc.enrichment_run_at else None,
        "tones": [
            {
                "chapter_position": row.chapter_position,
                "emotion": row.emotion,
                "secondary_emotions": row.secondary_emotions,
                "sentiment": row.sentiment,
                "intensity": row.intensity,
                "registers": row.registers,
                "evidence": row.evidence,
                # tone without the outlier passages (POST .../core_tone); null until asked
                "core_tone": row.core_tone,
                "prompt_version": row.prompt_version,
            }
            for row in rows
        ],
    })


@bp.route("/document/<int:doc_id>/control_questions", methods=["GET"])
def document_control_questions(doc_id: int):
    """Return stored control-question answers, whole-document rows first, then chapter by chapter."""
    from library.db.models import DocumentControlAnswer

    session = get_scoped_session()
    if session.get(Document, doc_id) is None:
        abort(404, f"Document {doc_id} not found")

    rows = (
        session.query(DocumentControlAnswer)
        .filter(DocumentControlAnswer.document_id == doc_id)
        .order_by(
            DocumentControlAnswer.chapter_position.asc().nullsfirst(),
            DocumentControlAnswer.id.asc(),
        )
        .all()
    )
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "control_questions": [
            {
                "chapter_position": row.chapter_position,
                "question_id": row.question_id,
                "question_header": row.question_header,
                "tags": row.tags,
                "answer_summary": row.answer_summary,
                "evidence": row.evidence,
                "prompt_version": row.prompt_version,
            }
            for row in rows
        ],
    })


@bp.route("/document/<int:doc_id>/select_control_questions", methods=["POST"])
def select_document_control_questions(doc_id: int):
    """Run the cheap-LLM control-question router on demand and store the answers.

    Same replace-semantics as `imports/select_control_questions.py`, exposed over
    REST so on-demand triggers (e.g. the /lenie-obsidian-note skill, Step 4) don't need
    direct ORM/DB access from the caller's machine.
    """
    from library.control_question_selection import refresh_document_control_answers

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    chapter_position = data.get("chapter_position")
    if chapter_position is not None and (not isinstance(chapter_position, int) or isinstance(chapter_position, bool)):
        return jsonify({"status": "error", "message": "chapter_position must be an integer"}), 400
    model = data.get("model")
    if model is not None and not isinstance(model, str):
        return jsonify({"status": "error", "message": "model must be a string"}), 400

    try:
        result = refresh_document_control_answers(session, doc, model, chapter_position=chapter_position)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("control question selection failed for %d", doc_id)
        return jsonify({"status": "error", "message": "Control question selection failed"}), 500

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "model": result["model"],
        "answers_count": len(result["rows"]),
        "chapters": result["chapters"],
    })


@bp.route("/document/<int:doc_id>/enrichment_status", methods=["GET"])
def document_enrichment_status(doc_id: int):
    """Report, per opt-in enrichment stage, whether it has already been run for
    this document — so the /chunks "Dodatkowe analizy" buttons can show
    "Uruchom ponownie" and a stored result count instead of always "Uruchom",
    even on a fresh page load with nothing run yet this session.
    """
    from library.db.models import (
        DocumentControlAnswer, DocumentEvent, DocumentInformationSource, DocumentTimePeriod, DocumentTone,
    )

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    def count(model) -> int:
        return session.scalar(
            select(func.count()).select_from(model).where(model.document_id == doc_id)
        ) or 0

    # events/time_periods/tones share doc.enrichment_run_at (set by their
    # refresh_* helpers); information_sources/control_questions don't touch
    # it, so row existence is the only available "has this run before" signal.
    shared_run_at = doc.enrichment_run_at.isoformat() if doc.enrichment_run_at else None
    stages = {
        "events": {"count": count(DocumentEvent), "last_run_at": shared_run_at},
        "time_periods": {"count": count(DocumentTimePeriod), "last_run_at": shared_run_at},
        "tones": {"count": count(DocumentTone), "last_run_at": shared_run_at},
        "information_sources": {"count": count(DocumentInformationSource), "last_run_at": None},
        "control_questions": {"count": count(DocumentControlAnswer), "last_run_at": None},
    }
    return jsonify({"status": "success", "doc_id": doc_id, "stages": stages})


# Reader "Stan przetwarzania" checklist. Which steps count as REQUIRED for the
# "gotowy" verdict depends on document type — a `link` carries only metadata and
# never gets a body, an `obsidian_note` is embedded whole with no chunk-analysis/
# enrichment/quality pipeline (see obsidian_reimport_service.py). Steps outside a
# type's required set are either optional metadata or not applicable.
_READINESS_REQUIRED_BY_TYPE = {
    "webpage": {"content", "chunks", "embeddings", "ner", "enrichment", "quality", "tags"},
    "link": {"content"},
    "youtube": {"content", "chunks", "embeddings", "ner", "enrichment", "tags"},
    "movie": {"content", "chunks", "embeddings", "ner", "enrichment", "tags"},
    "text": {"content", "chunks", "embeddings", "ner", "enrichment", "tags"},
    "email": {"content", "chunks", "embeddings", "ner", "enrichment", "tags"},
    "social_media_post": {"content", "embeddings", "ner", "tags"},
    "text_message": {"content", "embeddings"},
    "obsidian_note": {"content", "embeddings"},
    "recipe": {"content", "embeddings"},
}
_READINESS_OPTIONAL_BY_TYPE = {"obsidian_note": {"ner", "tags"}}
_READINESS_DEFAULT_REQUIRED = {"content", "embeddings", "ner", "tags"}
_READINESS_OPEN_CHUNK_STATUSES = ("pending", "needs_reanalysis", "split_requested", "split")


@bp.route("/document/<int:doc_id>/readiness", methods=["GET"])
def document_readiness(doc_id: int):
    """Per-stage done/todo checklist + overall verdict for the /read view.

    Lets the reader show at a glance whether a document has been taken all the
    way through the pipeline (chunks, embeddings, NER, enrichment, quality,
    tags) or still needs work — and, for each missing step, where to go to
    finish it. Read-only; every signal is a column/row that already exists.
    """
    from library.document_analysis_service import _extract_text

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    doc_type = doc.document_type or ""
    required = _READINESS_REQUIRED_BY_TYPE.get(doc_type, _READINESS_DEFAULT_REQUIRED)
    optional = _READINESS_OPTIONAL_BY_TYPE.get(doc_type, set())
    chunks_link = f"/chunks/{doc_id}"
    editor_link = f"/{doc_type}/{doc_id}" if doc_type in ("webpage", "link", "youtube", "movie", "email") else None

    text, _field = _extract_text(doc, prefer_md=True, min_length=0)
    text_len = len(text or "")

    run = _latest_run_for_document(session, doc_id)
    run_total = run_pending = 0
    if run is not None:
        run_total = session.scalar(
            select(func.count()).select_from(DocumentChunk).where(DocumentChunk.run_id == run.id)
        ) or 0
        run_pending = session.scalar(
            select(func.count()).select_from(DocumentChunk).where(
                DocumentChunk.run_id == run.id,
                DocumentChunk.status.in_(_READINESS_OPEN_CHUNK_STATUSES),
            )
        ) or 0

    embeddings_count = session.scalar(
        select(func.count()).select_from(DocumentEmbedding).where(
            DocumentEmbedding.document_id == doc_id,
            DocumentEmbedding.index_version == active_index_version(),
        )
    ) or 0

    tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
    thematic_tags = [t for t in tags if not t.startswith(("kraj-", "miejsce-"))]

    steps: list[dict] = []

    def add(key: str, label: str, state: str, detail: str | None = None, link: str | None = None) -> None:
        req = key in required
        if not req and key not in optional and state != "done":
            state = "na"
            detail = "nie dotyczy tego typu dokumentu"
        steps.append({
            "key": key, "label": label,
            "state": state,
            "detail": detail, "link": link if (state != "done" and req) else None,
            "required": req,
        })

    # 1. content
    if text_len:
        add("content", "Treść", "done", f"{text_len:,} znaków".replace(",", " "))
    else:
        add("content", "Treść", "todo", "brak użytecznego tekstu", editor_link)

    # 2. chunks
    if run is None:
        add("chunks", "Analiza chunków", "todo", "brak analizy", chunks_link)
    elif run.status == "reviewed" and run_pending == 0:
        add("chunks", "Analiza chunków", "done", f"{run_total} chunków, review zamknięty", chunks_link)
    else:
        detail = "review nie zamknięty" if run.status != "reviewed" else f"{run_pending} chunków do przejrzenia"
        add("chunks", "Analiza chunków", "partial", detail, chunks_link)

    # 3. embeddings
    if embeddings_count:
        add("embeddings", "Embeddingi", "done", f"{embeddings_count} wektorów", chunks_link)
    else:
        add("embeddings", "Embeddingi", "todo", "brak embeddingów", chunks_link)

    # 4. ner
    if doc.entities_checked_at is not None:
        add("ner", "Osoby i miejsca (NER)", "done",
            f"sprawdzone {doc.entities_checked_at.date().isoformat()}")
    elif doc.ner_unavailable_at is not None:
        add("ner", "Osoby i miejsca (NER)", "todo", "usługa NER była niedostępna", editor_link)
    else:
        add("ner", "Osoby i miejsca (NER)", "todo", "nie sprawdzono", editor_link)

    # 5. enrichment (oś czasu / tony / okresy / źródła / pytania kontrolne)
    if doc.enrichment_run_at is not None:
        add("enrichment", "Wzbogacenie", "done",
            f"uruchomione {doc.enrichment_run_at.date().isoformat()}")
    else:
        add("enrichment", "Wzbogacenie", "todo", "oś czasu / tony / okresy / źródła / pytania", chunks_link)

    # 6. quality (webpage/link only)
    if isinstance(doc.quality, dict) and doc.quality:
        score = doc.quality.get("score")
        add("quality", "Ocena jakości", "done",
            f"staranność {score}/100" if score is not None else "oceniona")
    else:
        add("quality", "Ocena jakości", "todo", "brak oceny", editor_link)

    # 7. thematic tags
    if thematic_tags:
        add("tags", "Tagi tematyczne", "done", ", ".join(thematic_tags[:6]))
    else:
        add("tags", "Tagi tematyczne", "todo", "brak tagów tematycznych", chunks_link)

    # 8. Obsidian note — informational, never counted toward the verdict
    note_paths = doc.obsidian_note_paths or []
    if doc_type == "obsidian_note":
        steps.append({"key": "obsidian_note", "label": "Notatka Obsidian", "state": "na",
                      "detail": "dokument jest notatką", "link": None, "required": False})
    elif note_paths:
        steps.append({"key": "obsidian_note", "label": "Notatka Obsidian", "state": "done",
                      "detail": note_paths[0] if len(note_paths) == 1 else f"{len(note_paths)} notatek",
                      "link": None, "required": False})
    else:
        steps.append({"key": "obsidian_note", "label": "Notatka Obsidian", "state": "todo",
                      "detail": "brak notatki (opcjonalnie)", "link": None, "required": False})

    required_steps = [s for s in steps if s["required"]]
    done_required = sum(1 for s in required_steps if s["state"] == "done")
    verdict = "ready" if done_required == len(required_steps) else "needs_work"

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "document_type": doc_type,
        "verdict": verdict,
        "required_done": done_required,
        "required_total": len(required_steps),
        "steps": steps,
    })


@bp.route("/document/<int:doc_id>/analysis_progress", methods=["GET"])
def document_analysis_progress(doc_id: int):
    """Stages of the text analysis with their state, for the progress bar on ``/youtube/:id``."""
    from library.analysis_progress import analysis_progress

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    return jsonify({"status": "success", "doc_id": doc_id, "stages": analysis_progress(session, doc)})


@bp.route("/document/<int:doc_id>/analysis_progress/finish", methods=["GET", "POST"])
def finish_document_analysis(doc_id: int):
    """Preview or queue chapter completion, or read the document's latest completion job."""
    from flask import g

    from library import finish_chapter_analysis as completion
    from library.job_queue import enqueue

    auth = getattr(g, "auth", None)
    if auth is None or auth.kind not in {"user", "service"}:
        abort(403, "User or service API key required")
    session = get_scoped_session()
    body = {}
    if request.method == "POST" and request.get_data(cache=True):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) - {"dry_run", "plan"}
                or not isinstance(body.get("dry_run", False), bool)):
            abort(400, "Expected a JSON object with optional boolean dry_run and plan from preview")
    start = request.method == "POST" and not body.get("dry_run")
    # Serialize enqueue requests for this document. The preview and status paths are read-only.
    doc = session.get(Document, doc_id, with_for_update={"key_share": True} if start else None)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    if request.method == "GET":
        job = completion.latest_job(session, doc_id)
        active = job is not None and job.status in completion.ACTIVE
        result = job.result if job is not None else None
        if job is not None and not active and result is None:
            result = {**(job.progress or {}), "cost": completion.job_cost(session, job.id)}
        return jsonify({
            "count": 0 if active else sum(len(item["chapters"]) for item in completion.current_plan(session, doc)),
            "job": {
                "job_id": job.id, "status": job.status, "progress": job.progress,
                "result": result, "error": job.error,
            } if job is not None else None,
        })

    if start:
        analysis_job = automatic.active_analysis_job(session, doc_id)
        if analysis_job is not None and (analysis_job.parameters or {}).get("automatic") is True:
            return jsonify(status="error", message="Trwa automatyczne przetwarzanie dokumentu."), 409
        active = completion.latest_job(session, doc_id, active_only=True)
        if active is not None:
            return jsonify(job_id=active.id, status=active.status), 202
    plan = completion.current_plan(session, doc)
    if not start:
        return jsonify(doc_id=doc_id, dry_run=True, plan=plan)
    if "plan" in body and body["plan"] != plan:
        return jsonify(status="error", message="Plan się zmienił. Pobierz go ponownie.", plan=plan), 409
    if not plan:
        return jsonify(job_id=None, status="done", plan=[])
    job = enqueue(
        session, completion.JOB_TYPE,
        {"document_id": doc_id, "input_digest": completion.input_digest(doc), "plan": plan},
        user_id=auth.user_id if auth.kind == "user" else None,
    )
    return jsonify(job_id=job.id, status=job.status), 202


@bp.route("/document/<int:doc_id>/analysis_progress/<stage>", methods=["PUT"])
def put_document_analysis_progress_mark(doc_id: int, stage: str):
    """Mark one stage as done by hand (``{"done": true}``) or withdraw the mark (``{"done": false}``)."""
    from library.analysis_progress import STAGE_KEYS, analysis_progress, set_stage_mark

    done = (request.get_json(silent=True) or {}).get("done")
    if not isinstance(done, bool):
        return jsonify({"status": "error", "message": "done must be a boolean"}), 400
    if stage not in STAGE_KEYS:
        return jsonify({"status": "error", "message": "Unknown stage"}), 400
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")
    set_stage_mark(doc, stage, done)
    session.commit()
    return jsonify({"status": "success", "doc_id": doc_id, "stages": analysis_progress(session, doc)})


@bp.route("/document/<int:doc_id>/enrich", methods=["POST"])
def enrich_document_stage(doc_id: int):
    """Run one opt-in reader enrichment stage.

    These analyses used to run as an implicit side effect of creating
    embeddings.  Keeping each stage explicit makes their cost and purpose
    visible in the YouTube review flow.
    """
    from library.document_analysis_service import _extract_text

    data = request.get_json(silent=True) or {}
    stage = data.get("stage")
    allowed = {"events", "time_periods", "tones", "information_sources", "control_questions"}
    if stage not in allowed:
        return jsonify({"status": "error", "message": "Invalid enrichment stage"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    model = data.get("model")
    if model is not None and not isinstance(model, str):
        return jsonify({"status": "error", "message": "model must be a string"}), 400
    if not model:
        run = _latest_run_for_document(session, doc_id)
        model = run.model if run else DEFAULT_LLM_MODEL

    try:
        if stage == "events":
            from library.timeline_events import refresh_document_events
            result = refresh_document_events(session, doc, model)
        elif stage == "time_periods":
            from library.time_periods import refresh_document_periods
            result = refresh_document_periods(session, doc, model)
        elif stage == "tones":
            from library.tones import refresh_document_tones
            result = refresh_document_tones(session, doc, model)
        elif stage == "information_sources":
            text, _ = _extract_text(doc, prefer_md=True)
            if not text:
                return jsonify({"status": "error", "message": "Document has no usable text"}), 400
            from library.information_provenance import refresh_document_information_sources
            result = refresh_document_information_sources(session, doc, text, model)
        else:
            from library.control_question_selection import refresh_document_control_answers
            result = refresh_document_control_answers(session, doc, model)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("enrichment stage %s failed for document %s", stage, doc_id)
        return jsonify({"status": "error", "message": "Enrichment stage failed"}), 500

    # refresh_document_events/periods/tones/control_answers stash the newly
    # created ORM rows under "rows" for the caller's convenience — not JSON
    # serializable, and the frontend only needs the counts already present
    # in result's other list fields (events/periods/tones/answers/sources).
    result.pop("rows", None)
    if stage == "events" and result.get("kept_previous"):
        from library.timeline_events import KEPT_EVENTS_MESSAGE
        return jsonify({"status": "error", "message": KEPT_EVENTS_MESSAGE}), 422
    return jsonify({"status": "success", "doc_id": doc_id, "stage": stage, "result": result})


@bp.route("/document/<int:doc_id>/anchor/<string:anchor_id>", methods=["GET"])
def document_anchor(doc_id: int, anchor_id: str):
    """Resolve an in-text anchor marker ("[#anchor_id]", inserted by e.g.
    library.book_pdf_import._link_table_captions() before a book's real table
    occurrences) to the reader chapter position it currently falls in.

    Chapter position is computed fresh here rather than trusting a number
    baked into text_md at import time, since detect_chapters()'s numbering
    depends on the document's current text (edits, "(wstęp)" presence) —
    the same reason GET /document/<id>/chapters computes it on every call.
    Pass ?reader=1 to match the compacted chapter list the reader UI actually
    shows for short multi-chapter articles (irrelevant for books, included
    for consistency with GET /document/<id>/chapters).
    """
    from library.document_analysis_service import _extract_text
    from library.text_functions import detect_chapters

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    text, _field = _extract_text(doc, prefer_md=True)
    marker = f"[#{anchor_id}]"
    marker_pos = text.find(marker) if text else -1
    if marker_pos == -1:
        return jsonify({"status": "error", "message": f"Anchor {anchor_id!r} not found"}), 404

    chapters = detect_chapters(text)
    if request.args.get("reader") == "1" and chapters:
        chapters, _reader_compact = _compact_reader_chapters(text, chapters)
    match = next((c for c in chapters if c["char_start"] <= marker_pos < c["char_end"]), None)
    if match is None:
        return jsonify({"status": "error", "message": "Anchor found but not inside any chapter"}), 404

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "anchor_id": anchor_id,
        "position": match["position"],
        "title": match["title"],
    })


@bp.route("/document/<int:doc_id>/entity_occurrences", methods=["GET"])
def document_entity_occurrences(doc_id: int):
    """Per-chapter occurrence counts of an entity name in the document (?text=).

    Backs the "occurrences in this book" drill-down on the person page:
    "Putin: rozdz. 2 ×5, rozdz. 18 ×1, …". Counting reuses the stored surface
    variants of the document's entity (all inflected forms), the same
    word-start matching as the chapter-scoped sidebar; when the document has
    no such entity, the raw text is matched directly. Chapter positions match
    GET /document/<id>/chapters: markdown H1/H2 chapters when the text has
    them, otherwise the TEMAT-chunk fallback (YouTube/movie transcripts).
    """
    import re

    from library.document_analysis_service import _extract_text
    from library.text_functions import detect_chapters

    entity_text = (request.args.get("text") or "").strip()
    if not entity_text:
        return jsonify({"status": "error", "message": "text parameter required"}), 400

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    doc_text, _field = _extract_text(doc, prefer_md=True)
    if not doc_text:
        return jsonify({"status": "error", "message": "Document has no usable text"}), 400

    from library.db.models import DocumentEntity

    rows = (
        session.query(DocumentEntity)
        .filter(DocumentEntity.document_id == doc_id, DocumentEntity.entity_text == entity_text)
        .all()
    )
    needles = {v for row in rows for v in (row.variants or [])} or {entity_text}
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(n) for n in sorted(needles)) + ")", re.IGNORECASE,
    )

    md_chapters = detect_chapters(doc_text)
    if md_chapters:
        occurrences = [
            {"position": ch["position"], "title": ch["title"], "count": count}
            for ch in md_chapters
            if (count := len(pattern.findall(doc_text[ch["char_start"]:ch["char_end"]])))
        ]
    else:
        # no markdown chapters — count inside the TEMAT-chunk chapters the
        # reader uses for transcripts (positions match /document/<id>/chapters)
        run = _latest_run_for_document(session, doc_id)
        chunks_by_id = {c.id: c for c in run.chunks} if run else {}
        occurrences = [
            {"position": ch["position"], "title": ch["title"], "count": count}
            for ch in (_chunk_based_chapters(run) if run else [])
            if (chunk := chunks_by_id[ch["chunk_id"]])
            and (count := len(pattern.findall(chunk.corrected_text or chunk.original_text or "")))
        ]
    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "text": entity_text,
        "total": len(pattern.findall(doc_text)),
        "occurrences": occurrences,
    })


@bp.route("/analysis_job/<job_id>", methods=["GET"])
def get_analysis_job(job_id: str):
    """Poll a persistent analysis job."""
    session = get_scoped_session()
    job = session.get(DocumentAnalysisJob, job_id)
    if job is None:
        return jsonify({"status": "error", "message": "Job not found"}), 404
    start_analysis_worker()
    return jsonify({"status": "success", "job": _analysis_job_dict(job)})


@bp.route("/document/<int:doc_id>/analysis_job", methods=["GET"])
def get_document_analysis_job(doc_id: int):
    """Latest active job for a document, used to resume UI monitoring."""
    session = get_scoped_session()
    if session.get(Document, doc_id) is None:
        abort(404, f"Document {doc_id} not found")
    job = automatic.active_analysis_job(session, doc_id)
    if job is None and request.args.get("include_automatic_result") == "1":
        job = session.scalars(
            select(DocumentAnalysisJob).where(
                DocumentAnalysisJob.document_id == doc_id,
                DocumentAnalysisJob.parameters["automatic"].as_boolean().is_(True),
            ).order_by(DocumentAnalysisJob.created_at.desc()).limit(1)
        ).first()
    start_analysis_worker()
    if job is not None:
        _analysis_worker_wakeup.set()
    return jsonify({
        "status": "success", "doc_id": doc_id,
        "job": _analysis_job_dict(job) if job else None,
    })

@bp.route("/analysis_runs", methods=["GET"])
def list_runs():
    doc_id = request.args.get("doc_id", type=int)
    if not doc_id:
        return jsonify({"status": "error", "message": "doc_id required"}), 400

    session = get_scoped_session()
    runs = session.scalars(
        select(DocumentAnalysisRun)
        .where(DocumentAnalysisRun.document_id == doc_id)
        .order_by(DocumentAnalysisRun.created_at.desc())
    ).all()

    return jsonify({
        "status": "success",
        "doc_id": doc_id,
        "runs": [
            {
                "id": r.id,
                "model": r.model,
                "chunk_size": r.chunk_size,
                "mode": r.mode,
                "status": r.status,
                "scope": r.scope,
                "created_at": r.created_at.isoformat(),
                "chunk_count": len(r.chunks),
                "temat_count": sum(1 for c in r.chunks if c.type == "TEMAT"),
                "analyzed_count": sum(
                    1 for c in r.chunks if c.type == "TEMAT" and c.topic
                ),
                "approved_count": sum(
                    1 for c in r.chunks if c.type == "TEMAT" and c.status == "approved"
                ),
                "workflow_stage": (
                    "superseded" if r.status == "superseded"
                    else "reviewed" if r.status == "reviewed"
                    else "analysis" if any(c.type == "TEMAT" and c.summary for c in r.chunks)
                else "cleanup_proposal" if any(c.type in {"ZRODLA", "REKLAMA", "SZUM"} for c in r.chunks)
                    else "split_proposal"
                ),
            }
            for r in runs
        ],
    })


# ---------------------------------------------------------------------------
# API: GET /analysis_run/<run_id>/chunks
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/chunks", methods=["GET"])
def get_run_chunks(run_id: int):
    """Run data with chunks and topic sections.

    Query params (all optional — omit all for the classic full response):
        lite=1       — chunk dicts without full texts (text_preview/text_length
                       instead); segments are skipped too. For book-sized runs.
        section_id   — only chunks of that topic section (by chunk_positions).
        positions    — comma-separated chunk positions (e.g. "1,3,6") — only
                       those chunks. Combine with omitting lite to fetch full
                       text for a handful of positions without pulling the
                       whole (possibly book-sized) run.
        offset/limit — slice of the (possibly section/positions-filtered) chunk list.
    """
    lite = request.args.get("lite", type=int) == 1
    section_id = request.args.get("section_id", type=int)
    positions_param = request.args.get("positions")
    offset = request.args.get("offset", 0, type=int)
    limit = request.args.get("limit", type=int)

    wanted_positions: set[int] | None = None
    if positions_param:
        try:
            wanted_positions = {int(p.strip()) for p in positions_param.split(",") if p.strip()}
        except ValueError:
            return jsonify({"status": "error",
                            "message": "positions must be a comma-separated list of integers"}), 400

    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    doc = session.get(Document, run.document_id)
    author_persons = []
    if isinstance(doc, Document):
        from library.author_service import get_document_authors
        author_persons = get_document_authors(session, run.document_id)
    segments = [] if lite else _parse_segments(doc.text_raw if doc else None)
    # chunk.seg_start/seg_end are indices into this segment list, not seconds —
    # re-parse in lite mode too (skipped above) so chapter assignment still works.
    chapter_segments = segments or (_parse_segments(doc.text_raw) if lite and doc is not None and doc.chapter_list else [])

    topic_sections = session.scalars(
        select(DocumentTopicSection)
        .where(DocumentTopicSection.run_id == run_id)
        .order_by(DocumentTopicSection.position)
    ).all()

    all_chunks = run.chunks  # ordered by position (relationship order_by)
    chunk_ids = [c.id for c in all_chunks]
    embedded_chunk_ids: set[int] = set()
    if chunk_ids:
        embedded_chunk_ids = set(session.scalars(
            select(DocumentEmbedding.chunk_id)
            .where(DocumentEmbedding.chunk_id.in_(chunk_ids))
            .distinct()
        ).all())

    from library.country_gazetteer import slug_to_name

    doc_tags = [t.strip() for t in ((doc.tags if doc else None) or "").split(",") if t.strip()]
    country_slugs = [t[len("kraj-"):] for t in doc_tags if t.startswith("kraj-")]
    doc_countries = [{"slug": slug, "name_pl": slug_to_name(slug) or slug} for slug in country_slugs]
    doc_thematic_tags = [t for t in doc_tags if not t.startswith("kraj-")]

    video_chapters = _video_chapters_seconds(doc)
    video_chapter_starts = [ch["start_seconds"] for ch in video_chapters]

    chunks = all_chunks
    if section_id is not None:
        section = next((ts for ts in topic_sections if ts.id == section_id), None)
        if section is None:
            return jsonify({"status": "error",
                            "message": f"Topic section {section_id} not found in run {run_id}"}), 404
        wanted = set(section.chunk_positions or [])
        chunks = [c for c in chunks if c.position in wanted]
    if wanted_positions is not None:
        chunks = [c for c in chunks if c.position in wanted_positions]
    chunk_total = len(chunks)
    if offset:
        chunks = chunks[offset:]
    if limit is not None:
        chunks = chunks[:limit]

    citations_by_chunk: dict[int, list[dict]] = {}
    returned_chunk_ids = [chunk.id for chunk in chunks]
    if returned_chunk_ids:
        citation_rows = session.execute(
            select(DocumentCitedPublication, CitedPublication)
            .join(CitedPublication, CitedPublication.id == DocumentCitedPublication.publication_id)
            .where(DocumentCitedPublication.chunk_id.in_(returned_chunk_ids))
            .order_by(DocumentCitedPublication.id)
        ).all()
        for link, publication in citation_rows:
            citations_by_chunk.setdefault(link.chunk_id, []).append({
                "id": link.id, "publication_id": publication.id,
                "title": publication.title, "pmid": publication.pmid,
                "pmcid": publication.pmcid, "doi": publication.doi,
                "canonical_url": publication.canonical_url,
            })

    def _section_stats(ts: DocumentTopicSection) -> dict:
        members = [c for c in all_chunks if c.position in set(ts.chunk_positions or [])]
        temat = [c for c in members if c.type == "TEMAT"]
        return {
            "chunk_count": len(members),
            "temat_count": len(temat),
            "approved_count": sum(1 for c in temat if c.status == "approved"),
            "notes_count": sum(1 for c in members if c.obsidian_note_paths),
        }

    return jsonify({
        "status": "success",
        "run": {
            "id": run.id,
            "model": run.model,
            "chunk_size": run.chunk_size,
            "mode": run.mode,
            "status": run.status,
            "scope": run.scope,
            "synthesis": run.synthesis,
            "prompt_versions": run.prompt_versions,
            "speakers": run.speakers or [],
            "created_at": run.created_at.isoformat(),
            "workflow_stage": (
                "superseded" if run.status == "superseded"
                else "reviewed" if run.status == "reviewed"
                else "analysis" if any(c.type == "TEMAT" and c.summary for c in all_chunks)
                else "cleanup_proposal" if any(c.type in {"ZRODLA", "REKLAMA", "SZUM"} for c in all_chunks)
                else "split_proposal"
            ),
        },
        "document": {
            "id": doc.id if doc else None,
            "title": doc.title if doc else "",
            "url": doc.url if doc else "",
            "original_id": doc.original_id if doc else "",
            "document_type": doc.document_type if doc else "",
            "byline": getattr(doc, "byline", "") if doc else "",
            "byline_method": getattr(doc, "byline_method", None) if doc else None,
            "author_persons": author_persons,
            "countries": doc_countries,
            "thematic_tags": doc_thematic_tags,
            "quality": getattr(doc, "quality", None) if doc else None,
            "published_on": doc.published_on.isoformat() if doc and doc.published_on else None,
            "published_on_method": getattr(doc, "published_on_method", None) if doc else None,
            "video_chapters": video_chapters,
        },
        "segments": segments,
        "lite": lite,
        "offset": offset,
        "chunk_total": chunk_total,
        "chunks": [{
            **_chunk_to_dict(c, has_embeddings=c.id in embedded_chunk_ids, lite=lite,
                             doc_url=doc.url if doc else None),
            "cited_publications": citations_by_chunk.get(c.id, []),
            "chapter_titles": _chunk_chapters(
                c.seg_start, c.seg_end, chapter_segments, video_chapters, video_chapter_starts, c.original_text or "",
            ),
        } for c in chunks],
        "topic_sections": [
            {
                "id": ts.id,
                "position": ts.position,
                "type": ts.type,
                "title": ts.title,
                "summary": ts.summary,
                "prompt_versions": ts.prompt_versions,
                "chunk_positions": ts.chunk_positions,
                **_section_stats(ts),
            }
            for ts in topic_sections
        ],
    })


# ---------------------------------------------------------------------------
# API: PATCH /topic_section/<section_id>
# ---------------------------------------------------------------------------

@bp.route("/topic_section/<int:section_id>", methods=["PATCH", "OPTIONS"])
def update_topic_section(section_id: int):
    """Update a topic section. Body (JSON): {"title": "..."}."""
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"}), 200

    session = get_scoped_session()
    section = session.get(DocumentTopicSection, section_id)
    if section is None:
        abort(404, f"Topic section {section_id} not found")

    data = request.get_json() or {}
    if "title" in data:
        title = data["title"]
        if not isinstance(title, str) or not title.strip():
            return jsonify({"status": "error", "message": "title must be a non-empty string"}), 400
        title = title.strip()[:500]
        if section.title != title:
            versions = dict(section.prompt_versions or {})
            versions.pop("title", None)
            section.prompt_versions = versions or None
        section.title = title
        section.updated_at = datetime.utcnow()
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to update topic section %d", section_id)
            return jsonify({"status": "error", "message": "DB error"}), 500

    return jsonify({
        "status": "success",
        "topic_section": {
            "id": section.id,
            "position": section.position,
            "type": section.type,
            "title": section.title,
            "summary": section.summary,
            "prompt_versions": section.prompt_versions,
            "chunk_positions": section.chunk_positions,
        },
    })


# ---------------------------------------------------------------------------
# API: PATCH /analysis_run/<run_id>
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>", methods=["PATCH", "OPTIONS"])
def update_run(run_id: int):
    """Update run workflow fields. Body (JSON): {"status": "created"|"in_review"|"reviewed"|"superseded"}."""
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"}), 200

    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json() or {}
    embedding_job_id = None
    if "status" in data:
        if data["status"] not in ALLOWED_RUN_STATUSES:
            return jsonify({"status": "error", "message": f"Invalid run status: {data['status']}"}), 400
        if _lock_for_manual_indexing(session, run.document_id):
            return jsonify(status="error", message="Trwa automatyczne przetwarzanie dokumentu."), 409
        run.status = data["status"]
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to update run %d", run_id)
            return jsonify({"status": "error", "message": "DB error"}), 500

        # Newly analysed chunks are pending. Closing human review is the safe
        # boundary for indexing only approved TEMAT content.
        if data["status"] == "reviewed":
            approved_count = session.scalar(
                select(func.count()).select_from(DocumentChunk).where(
                    DocumentChunk.run_id == run_id,
                    DocumentChunk.type == "TEMAT",
                    DocumentChunk.status == "approved",
                )
            ) or 0
            if approved_count:
                embedding_job_id = _start_embedding_job(run_id, run.document_id)

    return jsonify({
        "status": "success",
        "run": {"id": run.id, "mode": run.mode, "status": run.status, "scope": run.scope},
        "embedding_job_id": embedding_job_id,
    })


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/mark_notes_not_needed
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/mark_notes_not_needed", methods=["POST", "OPTIONS"])
def mark_run_notes_not_needed(run_id: int):
    """Bulk "no more chunk notes here". Body (JSON, optional): {"value": bool}
    (default true).

    value=true  → flag every TEMAT chunk of the run that has no Obsidian note
                  yet as "note not needed" (chunks that already have a note are
                  left alone — the flag is about work still outstanding).
    value=false → clear the flag on every TEMAT chunk of the run (undo).

    The flag only removes chunks from the "missing Obsidian notes" counter and
    filter; approved chunks are still embedded as normal.
    """
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"}), 200

    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json(silent=True) or {}
    value = data.get("value", True)
    if not isinstance(value, bool):
        return jsonify({"status": "error", "message": "value must be a boolean"}), 400

    chunks = session.scalars(
        select(DocumentChunk).where(
            DocumentChunk.run_id == run_id,
            DocumentChunk.type == "TEMAT",
        )
    ).all()

    changed = 0
    for chunk in chunks:
        if value:
            if chunk.obsidian_note_paths or chunk.obsidian_note_not_needed:
                continue
        elif not chunk.obsidian_note_not_needed:
            continue
        chunk.obsidian_note_not_needed = value
        chunk.updated_at = datetime.utcnow()
        changed += 1

    if changed:
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to bulk-update note flags for run %d", run_id)
            return jsonify({"status": "error", "message": "DB error"}), 500

    return jsonify({"status": "success", "run_id": run_id, "value": value, "chunks_changed": changed})


# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/obsidian_notes
# ---------------------------------------------------------------------------

_MAX_NOTES_PER_SYNC = 50


def _valid_vault_relative_path(path) -> bool:
    if not isinstance(path, str) or not path.strip() or not path.endswith(".md"):
        return False
    normalized = path.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return False
    return ".." not in normalized.split("/")


@bp.route("/document/<int:doc_id>/obsidian_notes", methods=["POST", "OPTIONS"])
def record_obsidian_notes(doc_id: int):
    """Record vault notes written from a document, in one transaction.

    Body (JSON): {"notes": [{"path": "<vault-relative .md>", "chunk_positions": [int] | null}],
                  "run_id": int | null}

    - Appends every path to ``Document.obsidian_note_paths`` (deduplicated) and sets
      ``reviewed_at`` only when it is still NULL.
    - With ``run_id`` (must belong to the document and not be ``superseded``), appends
      a note's path to the TEMAT chunks of that run at its ``chunk_positions`` (deduplicated).
      ``chunk_positions`` null/absent = document-level only. Unknown or non-TEMAT positions
      reject the whole request (400); nothing is written. Chunk status is never changed.
    Idempotent: repeating the same body changes nothing.
    """
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"}), 200

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    notes = data.get("notes")
    run_id = data.get("run_id")
    if not isinstance(notes, list) or not notes or len(notes) > _MAX_NOTES_PER_SYNC:
        return jsonify({"status": "error", "message": f"notes must be a list of 1..{_MAX_NOTES_PER_SYNC} items"}), 400
    if run_id is not None and (not isinstance(run_id, int) or isinstance(run_id, bool)):
        return jsonify({"status": "error", "message": "run_id must be an integer or null"}), 400

    parsed: list[tuple[str, list[int] | None]] = []
    for item in notes:
        path = item.get("path") if isinstance(item, dict) else None
        positions = item.get("chunk_positions") if isinstance(item, dict) else None
        if not _valid_vault_relative_path(path):
            return jsonify({"status": "error", "message": f"invalid note path: {path!r}"}), 400
        if positions is not None and (
            not isinstance(positions, list)
            or not all(isinstance(p, int) and not isinstance(p, bool) for p in positions)
        ):
            return jsonify({"status": "error", "message": "chunk_positions must be a list of integers or null"}), 400
        if positions and run_id is None:
            return jsonify({"status": "error", "message": "chunk_positions require run_id"}), 400
        parsed.append((path.replace("\\", "/"), positions))

    chunks_by_position: dict[int, DocumentChunk] = {}
    if run_id is not None:
        run = session.get(DocumentAnalysisRun, run_id)
        if run is None or run.document_id != doc_id:
            return jsonify({"status": "error", "message": f"Run {run_id} does not belong to document {doc_id}"}), 400
        if run.status == "superseded":
            return jsonify({"status": "error", "message": f"Run {run_id} is superseded"}), 400
        run_chunks = session.scalars(
            select(DocumentChunk).where(DocumentChunk.run_id == run_id, DocumentChunk.type == "TEMAT")
        ).all()
        chunks_by_position = {c.position: c for c in run_chunks}
        for path, positions in parsed:
            unknown = [p for p in (positions or []) if p not in chunks_by_position]
            if unknown:
                return jsonify({
                    "status": "error",
                    "message": f"positions {unknown} are not TEMAT chunks of run {run_id}",
                }), 400

    doc_paths = list(doc.obsidian_note_paths or [])
    chunk_changes: dict[int, list[str]] = {}
    for path, positions in parsed:
        if path not in doc_paths:
            doc_paths.append(path)
        for position in positions or []:
            chunk = chunks_by_position[position]
            current = chunk_changes.get(position, list(chunk.obsidian_note_paths or []))
            if path not in current:
                current.append(path)
            chunk_changes[position] = current

    if doc_paths != list(doc.obsidian_note_paths or []):
        doc.obsidian_note_paths = doc_paths
    if doc.reviewed_at is None:
        doc.reviewed_at = datetime.utcnow()
    chunks_changed = 0
    for position, paths in chunk_changes.items():
        chunk = chunks_by_position[position]
        if paths != list(chunk.obsidian_note_paths or []):
            chunk.obsidian_note_paths = paths
            chunk.updated_at = datetime.utcnow()
            chunks_changed += 1

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to record obsidian notes for document %d", doc_id)
        return jsonify({"status": "error", "message": "DB error"}), 500

    return jsonify({
        "status": "success",
        "document_id": doc_id,
        "obsidian_note_paths": list(doc.obsidian_note_paths or []),
        "reviewed_at": doc.reviewed_at.isoformat() if doc.reviewed_at else None,
        "run_id": run_id,
        "chunks_changed": chunks_changed,
    })


# ---------------------------------------------------------------------------
# API: DELETE /analysis_run/<run_id>
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>", methods=["DELETE"])
def delete_run(run_id: int):
    """Delete an analysis run with all its chunks and topic sections.

    Document-level obsidian_note_paths stay intact; only the chunk-level
    note links stored on this run's chunks are lost.
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    chunk_count = len(run.chunks)
    try:
        session.delete(run)  # ORM cascade removes chunks and topic_sections
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to delete run %d", run_id)
        return jsonify({"status": "error", "message": "DB error"}), 500

    logger.info("Deleted analysis run %d (%d chunks)", run_id, chunk_count)
    return jsonify({"status": "success", "deleted_run_id": run_id, "chunk_count": chunk_count})


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/apply_cleanup
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/apply_cleanup", methods=["POST"])
def apply_run_cleanup(run_id: int):
    """Overwrite the source with retained TEMAT and ZRODLA chunks.

    Article-mode runs are a full partition of the source text, so joining the
    TEMAT/ZRODLA chunks (which already carry manual line removals) yield the
    cleaned document: REKLAMA/SZUM chunks and removed lines disappear, while
    the bibliography remains available for provenance and quality scoring.
    After this, a fresh analysis run ("zaproponuj nowy podział") starts clean.

    Transcript runs are rejected: their chunk texts were transformed before
    splitting (speaker labels, filler removal), so the join is not the source.
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")
    if run.mode != "article":
        return jsonify({"status": "error",
                        "message": "apply_cleanup works only for article-mode runs"}), 400

    chunks = session.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.run_id == run_id)
        .order_by(DocumentChunk.position)
    ).all()
    retained = [c for c in chunks if c.type in {"TEMAT", "ZRODLA"}]
    temat = [c for c in retained if c.type == "TEMAT"]
    cleaned = "\n\n".join(c.original_text for c in retained).strip()
    if not cleaned:
        return jsonify({"status": "error", "message": "Run has no TEMAT chunks"}), 400

    doc = session.get(Document, run.document_id)
    if doc is None:
        abort(404, f"Document {run.document_id} not found")

    # Write back to the same field an article-mode analysis would read
    from library.document_analysis_service import _extract_text
    _, field = _extract_text(doc, prefer_md=True)
    if field not in ("text", "text_md"):
        return jsonify({"status": "error",
                        "message": f"Cannot apply cleanup to source field: {field or 'none'}"}), 400

    length_before = len(getattr(doc, field) or "")
    setattr(doc, field, cleaned)
    doc.entities_checked_at = None
    doc.ner_unavailable_at = None

    # Log dropped SZUM/REKLAMA chunks as cleaner-training data. Deduped by
    # chunk_id so a repeated apply_cleanup does not double-log.
    dropped = [c for c in chunks if c.type in {"REKLAMA", "SZUM"}]
    if dropped:
        already_logged = set(session.scalars(
            select(DocumentRemovedLine.chunk_id)
            .where(DocumentRemovedLine.run_id == run_id,
                   DocumentRemovedLine.source == "szum_chunk")
        ).all())
        for c in dropped:
            if c.id not in already_logged:
                _log_removed_lines(
                    session, document_id=run.document_id, run_id=run_id,
                    chunk_id=c.id, lines=[c.original_text], source="szum_chunk",
                )

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("apply_cleanup DB save failed for run %d", run_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    logger.info("apply_cleanup run %d: %s %d -> %d chars (%d TEMAT / %d chunks)",
                run_id, field, length_before, len(cleaned), len(temat), len(chunks))
    return jsonify({
        "status": "success",
        "field": field,
        "length_before": length_before,
        "length_after": len(cleaned),
        "temat_chunks": len(temat),
        "dropped_chunks": len(chunks) - len(temat),
    })


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/generate_embeddings
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/generate_embeddings", methods=["POST"])
def generate_embeddings(run_id: int):
    """Start an async job generating embeddings from this run's approved TEMAT chunks.

    Returns immediately with {job_id}. Poll GET /embedding_job/<job_id> for status.
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    if _lock_for_manual_indexing(session, run.document_id):
        return jsonify(status="error", message="Trwa automatyczne przetwarzanie dokumentu."), 409
    job_id = _start_embedding_job(run_id, run.document_id)

    return jsonify({"status": "started", "job_id": job_id, "run_id": run_id})


def _lock_for_manual_indexing(session, document_id):
    session.get(Document, document_id, with_for_update={"key_share": True})
    job = automatic.active_analysis_job(session, document_id)
    return job is not None and (job.parameters or {}).get("automatic") is True


@bp.route("/embedding_job/<job_id>", methods=["GET"])
def get_embedding_job(job_id: str):
    """Poll status of an async embedding job started by POST /analysis_run/<id>/generate_embeddings."""
    job = _embedding_jobs.get(job_id)
    if job is None:
        return jsonify({"status": "error", "message": "Job not found"}), 404
    return jsonify({"status": "success", "job": job})


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/extract_speakers
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/extract_speakers", methods=["POST"])
def extract_speakers(run_id: int):
    """Extract speaker names from a few chunks using LLM.

    By default uses the intro text (first 3 chunks' original_text, ordered by
    position) where participants typically introduce themselves. Pass
    chunk_ids (JSON body) to use specific chunk(s) instead — e.g. a single
    chunk the reviewer has manually split out to contain just the
    self-introductions, so detection doesn't need the surrounding chunks.
    Saves result to run.speakers.
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json(silent=True) or {}
    chunk_ids = data.get("chunk_ids")

    if chunk_ids:
        if not isinstance(chunk_ids, list) or not all(isinstance(i, int) for i in chunk_ids):
            return jsonify({"status": "error", "message": "chunk_ids must be a list of integers"}), 400
        intro_chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.id.in_(chunk_ids))
            .order_by(DocumentChunk.position)
        ).all()
        if len(intro_chunks) != len(set(chunk_ids)):
            return jsonify({"status": "error", "message": "One or more chunk_ids not found in this run"}), 400
    else:
        intro_chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.run_id == run_id)
            .order_by(DocumentChunk.position)
            .limit(3)
        ).all()

    intro_text = "\n\n".join(
        c.corrected_text or c.original_text or ""
        for c in intro_chunks
    ).strip()

    if not intro_text:
        return jsonify({"status": "error", "message": "No text in selected chunks"}), 400

    try:
        from library.chunk_llm_analysis import extract_speaker_info
        provenance = {}
        speakers = extract_speaker_info(intro_text, run.model, provenance=provenance)
    except Exception:
        logger.exception("extract_speaker_info failed for run %d", run_id)
        return jsonify({"status": "error", "message": "LLM call failed"}), 500

    run.speakers = speakers
    set_speaker_version(run, provenance.get("speaker_extraction"))
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for run %d speakers", run_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({"status": "success", "speakers": speakers})


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/set_monologue_speaker
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/set_monologue_speaker", methods=["POST"])
def set_monologue_speaker(run_id: int):
    """Mark the run as a monologue: the sole speaker is the document's author.

    No LLM call. The speaker is the first entry of Document.byline, or the
    optional JSON body field `name`. Saves result to run.speakers.
    """
    from library.chunk_llm_analysis import monologue_speaker_from_byline

    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json(silent=True) or {}
    doc = session.get(Document, run.document_id)
    speakers = monologue_speaker_from_byline(getattr(doc, "byline", None), data.get("name"))
    if not speakers:
        return jsonify({
            "status": "error",
            "message": "Dokument nie ma autora (byline) — podaj nazwę mówcy w polu `name`",
        }), 400

    run.speakers = speakers
    set_speaker_version(run, None)
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for run %d monologue speaker", run_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({"status": "success", "speakers": speakers})


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/extract_author
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/extract_author", methods=["POST"])
def extract_author(run_id: int):
    """Extract the article author's name (byline) using LLM.

    Pass chunk_ids (JSON body) to use specific chunk(s) instead — e.g. a
    chunk containing the byline the reviewer identified. Without chunk_ids,
    uses the head+tail of the whole document's text (a byline can appear at
    the start or the end of an article). Saves the result directly to the
    document's byline field, always overwriting any existing value — this is
    a reviewer-triggered manual action, unlike the automatic pipeline step in
    document_analysis_service.create_run() which never overwrites.

    Also isolates a trailing author-biography paragraph from doc.text_md, if
    one is found (extract_trailing_author_biography() — same mechanism as the
    11b2 pipeline step).
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json(silent=True) or {}
    chunk_ids = data.get("chunk_ids")
    context_text = data.get("context_text")

    if context_text is not None:
        if not isinstance(context_text, str):
            return jsonify({"status": "error", "message": "context_text must be a string"}), 400
        # A line-level reviewer action only needs a small local excerpt.  Keep
        # the request bounded even if a malformed client sends the whole book.
        source_text = context_text.strip()[:12000]
    elif chunk_ids:
        if not isinstance(chunk_ids, list) or not all(isinstance(i, int) for i in chunk_ids):
            return jsonify({"status": "error", "message": "chunk_ids must be a list of integers"}), 400
        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.id.in_(chunk_ids))
            .order_by(DocumentChunk.position)
        ).all()
        if len(chunks) != len(set(chunk_ids)):
            return jsonify({"status": "error", "message": "One or more chunk_ids not found in this run"}), 400
        source_text = "\n\n".join(
            c.corrected_text or c.original_text or "" for c in chunks
        ).strip()
    else:
        doc = session.get(Document, run.document_id)
        if doc is None:
            abort(404, f"Document {run.document_id} not found")
        from library.chunk_llm_analysis import head_tail_excerpt
        source_text = head_tail_excerpt(doc.text_md or doc.text or "")

    if not source_text:
        return jsonify({"status": "error", "message": "No text available for author extraction"}), 400

    try:
        from library.chunk_llm_analysis import extract_author_info
        provenance = {}
        author_names = extract_author_info(source_text, run.model, provenance=provenance)
    except Exception:
        logger.exception("extract_author_info failed for run %d", run_id)
        return jsonify({"status": "error", "message": "LLM call failed"}), 500

    if not author_names:
        return jsonify({"status": "success", "byline": None})

    doc = session.get(Document, run.document_id)
    if doc is None:
        abort(404, f"Document {run.document_id} not found")
    from library.author_service import set_document_authors
    author_persons = set_document_authors(session, doc, author_names, method="llm",
                                         prompt_version=provenance.get("author_extraction"))

    # The byline was just discovered by this manual action, so — same as the
    # 11b2 automatic fallback in document_analysis_service.create_run() —
    # extract_trailing_author_biography() never got a chance to isolate the
    # "o autorze" widget from doc.text_md before this run's chunks were split.
    # Do it now against the stored text_md: cheap (regex, no LLM), and keeps
    # the NEXT run/reclean from re-surfacing it as its own chunk.
    bio_paragraph_removed = False
    from library.author_biography import extract_trailing_author_biography, process_author_biography

    stripped_md, bio = extract_trailing_author_biography(doc.text_md or "", author_names[0])
    if bio:
        doc.text_md = stripped_md
        process_author_biography(session, doc, bio, run.model)
        bio_paragraph_removed = True

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for run %d author", run_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({
        "status": "success",
        "byline": doc.byline,
        "byline_method": doc.byline_method,
        "author_persons": author_persons,
        "bio_paragraph_removed": bio_paragraph_removed,
    })


# ---------------------------------------------------------------------------
# API: POST /analysis_run/<run_id>/extract_publication_date
# ---------------------------------------------------------------------------

@bp.route("/analysis_run/<int:run_id>/extract_publication_date", methods=["POST"])
def extract_publication_date(run_id: int):
    """Extract the article's publication date using LLM.

    Pass chunk_ids (JSON body) to use specific chunk(s) instead — e.g. a
    chunk containing the dateline the reviewer identified. Without chunk_ids,
    uses the head+tail of the whole document's text (a publication date
    usually appears near the byline at the start, or in a source line at the
    end). Saves the result directly to the document's published_on field,
    always overwriting any existing value — this is a reviewer-triggered
    manual action, mirroring extract_author above.
    """
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, run_id)
    if run is None:
        abort(404, f"Run {run_id} not found")

    data = request.get_json(silent=True) or {}
    chunk_ids = data.get("chunk_ids")
    context_text = data.get("context_text")

    if context_text is not None:
        if not isinstance(context_text, str):
            return jsonify({"status": "error", "message": "context_text must be a string"}), 400
        source_text = context_text.strip()[:12000]
    elif chunk_ids:
        if not isinstance(chunk_ids, list) or not all(isinstance(i, int) for i in chunk_ids):
            return jsonify({"status": "error", "message": "chunk_ids must be a list of integers"}), 400
        chunks = session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.id.in_(chunk_ids))
            .order_by(DocumentChunk.position)
        ).all()
        if len(chunks) != len(set(chunk_ids)):
            return jsonify({"status": "error", "message": "One or more chunk_ids not found in this run"}), 400
        source_text = "\n\n".join(
            c.corrected_text or c.original_text or "" for c in chunks
        ).strip()
    else:
        doc = session.get(Document, run.document_id)
        if doc is None:
            abort(404, f"Document {run.document_id} not found")
        from library.chunk_llm_analysis import head_tail_excerpt
        source_text = head_tail_excerpt(doc.text_md or doc.text or "")

    if not source_text:
        return jsonify({"status": "error", "message": "No text available for date extraction"}), 400

    try:
        from library.chunk_llm_analysis import extract_publication_date_info
        provenance = {}
        date_str = extract_publication_date_info(source_text, run.model, provenance=provenance)
    except Exception:
        logger.exception("extract_publication_date_info failed for run %d", run_id)
        return jsonify({"status": "error", "message": "LLM call failed"}), 500

    if not date_str:
        return jsonify({"status": "success", "published_on": None})

    try:
        parsed_date = date.fromisoformat(date_str)
    except ValueError:
        logger.warning("extract_publication_date_info: unparseable date %r for run %d", date_str, run_id)
        return jsonify({"status": "success", "published_on": None})

    doc = session.get(Document, run.document_id)
    if doc is None:
        abort(404, f"Document {run.document_id} not found")
    doc.published_on = parsed_date
    doc.published_on_method = "llm"
    set_output_version(doc, "publication_date_extraction", provenance.get("publication_date_extraction"))
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for run %d published_on", run_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({"status": "success", "published_on": parsed_date.isoformat(), "published_on_method": "llm"})


# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/published_on
# ---------------------------------------------------------------------------

@bp.route("/document/<int:doc_id>/published_on", methods=["POST"])
def set_published_on(doc_id: int):
    """Manually set (or clear) the document's publication date.

    Companion to extract_publication_date above — this is the reviewer typing
    a date directly (e.g. from the original page's calendar picker) instead
    of asking the LLM to find one.
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    date_str = data.get("published_on")

    if date_str is None:
        doc.published_on = None
        doc.published_on_method = None
    else:
        if not isinstance(date_str, str):
            return jsonify({"status": "error", "message": "published_on must be a string or null"}), 400
        try:
            doc.published_on = date.fromisoformat(date_str)
        except ValueError:
            return jsonify({"status": "error", "message": f"Invalid date {date_str!r}, expected YYYY-MM-DD"}), 400
        doc.published_on_method = "manual"

    set_output_version(doc, "publication_date_extraction", None)
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for document %d published_on", doc_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({
        "status": "success",
        "published_on": doc.published_on.isoformat() if doc.published_on else None,
        "published_on_method": doc.published_on_method,
    })


# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/byline
# ---------------------------------------------------------------------------

@bp.route("/document/<int:doc_id>/byline", methods=["POST"])
def set_byline(doc_id: int):
    """Manually set (or clear) the document's author(s) (byline).

    Companion to extract_author above — the reviewer pastes the byline from
    the original page instead of asking the LLM. Accepts co-authors in one
    string ("Michał Rogalski, Piotr Gruszka" — also "i"/"oraz"/";" work as
    separators) and links each of them in document_persons (role="author",
    confidence=manual_confirmed). null clears the author and its links.
    """
    from library.author_service import set_document_authors, split_author_names

    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    author_str = data.get("byline")
    if author_str is not None and not isinstance(author_str, str):
        return jsonify({"status": "error", "message": "byline must be a string or null"}), 400

    names = split_author_names(author_str or "")
    author_persons = set_document_authors(session, doc, names, method="manual")

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for document %d byline", doc_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({
        "status": "success",
        "byline": doc.byline,
        "byline_method": doc.byline_method,
        "author_persons": author_persons,
    })


# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/quality
# ---------------------------------------------------------------------------

@bp.route("/document/<int:doc_id>/quality", methods=["POST"])
def compute_document_quality(doc_id: int):
    """(Re)compute the article quality ("staranność") score on demand.

    Body (optional JSON): {"run_id": N} — which analysis run's chunks to score;
    defaults to the document's newest run. Deterministic penalties + one LLM
    rubric call with the run's model (library/article_quality.py). Saves the
    result to documents.quality and returns it.
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    data = request.get_json(silent=True) or {}
    run_id = data.get("run_id")
    if run_id is not None:
        run = session.get(DocumentAnalysisRun, run_id)
        if run is None or run.document_id != doc_id:
            return jsonify({"status": "error",
                            "message": f"Run {run_id} not found for document {doc_id}"}), 404
    else:
        run = session.scalars(
            select(DocumentAnalysisRun)
            .where(
                DocumentAnalysisRun.document_id == doc_id,
                DocumentAnalysisRun.status != "superseded",
            )
            .order_by(DocumentAnalysisRun.id.desc())
        ).first()
        if run is None:
            return jsonify({"status": "error",
                            "message": "No analysis run — run chunk analysis first"}), 400

    chunks = session.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.run_id == run.id)
        .order_by(DocumentChunk.position)
    ).all()
    if not chunks:
        return jsonify({"status": "error", "message": f"Run {run.id} has no chunks"}), 400

    sections = [
        {"type": c.type, "original": c.corrected_text or c.original_text or ""}
        for c in chunks
    ]
    try:
        from library.article_quality import compute_quality
        from library.llm_usage.context import llm_usage_context
        with llm_usage_context(document_id=doc_id, analysis_run_id=run.id):
            doc.quality = compute_quality(doc, sections, model=run.model, session=session)
    except Exception:
        logger.exception("quality computation failed for document %d", doc_id)
        return jsonify({"status": "error", "message": "Quality computation failed"}), 500

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for document %d quality", doc_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({"status": "success", "run_id": run.id, "quality": doc.quality})


# ---------------------------------------------------------------------------
# API: POST /document/<doc_id>/report_extraction_issue
# ---------------------------------------------------------------------------

@bp.route("/document/<int:doc_id>/report_extraction_issue", methods=["POST"])
def report_extraction_issue(doc_id: int):
    """Reviewer-reported flag: the extracted article text is truncated or wrong
    compared with the original page.

    Sets processing_status=NEED_MANUAL_REVIEW + processing_error_code=ARTICLE_TRUNCATED,
    so the document lands in the default manual-review queue on the list page
    and the error is visible next to its state.
    """
    session = get_scoped_session()
    doc = session.get(Document, doc_id)
    if doc is None:
        abort(404, f"Document {doc_id} not found")

    doc.processing_status = "NEED_MANUAL_REVIEW"
    doc.processing_error_code = "ARTICLE_TRUNCATED"
    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed reporting extraction issue for document %d", doc_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({
        "status": "success",
        "processing_status": doc.processing_status,
        "processing_error_code": doc.processing_error_code,
    })


# ---------------------------------------------------------------------------
# API: PATCH /chunk/<chunk_id>
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>", methods=["PATCH", "OPTIONS"])
def update_chunk(chunk_id: int):
    if request.method == "OPTIONS":
        return jsonify({"status": "ok"}), 200

    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")

    data = request.get_json() or {}
    changed = False
    if "type" in data or "topic" in data:
        # Clear labels against the latest state if a reanalysis just finished.
        try:
            session.refresh(chunk, with_for_update=True)
        except InvalidRequestError:
            session.rollback()
            abort(404, f"Chunk {chunk_id} not found")
    versions = dict(chunk.prompt_versions or {})

    if "status" in data:
        if data["status"] not in ALLOWED_STATUSES:
            return jsonify({"status": "error", "message": f"Invalid status: {data['status']}"}), 400
        chunk.status = data["status"]
        changed = True

    if "type" in data:
        if data["type"] not in ALLOWED_TYPES:
            return jsonify({"status": "error", "message": f"Invalid type: {data['type']}"}), 400
        if chunk.type != data["type"]:
            versions.pop("type", None)
        chunk.type = data["type"]
        changed = True

    if "topic" in data:
        topic = data["topic"] or None
        if chunk.topic != topic:
            versions.pop("topic", None)
        chunk.topic = topic
        changed = True

    if "obsidian_note_not_needed" in data:
        val = data["obsidian_note_not_needed"]
        if not isinstance(val, bool):
            return jsonify({"status": "error", "message": "obsidian_note_not_needed must be a boolean"}), 400
        chunk.obsidian_note_not_needed = val
        changed = True

    manually_removed: list[str] = []
    if "original_text" in data:
        # Manual cleanup: UI line-removal mode sends the whole edited text
        val = data["original_text"]
        if not isinstance(val, str):
            return jsonify({"status": "error", "message": "original_text must be a string"}), 400
        manually_removed = _removed_lines_diff(chunk.original_text, val)
        chunk.original_text = val
        changed = True

    doc_lines_removed = 0
    removed_lines = data.get("remove_lines_from_document") or []
    if removed_lines:
        # Propagate cleanup to the source document: drop ALL whole-line exact
        # matches (junk lines like player controls repeat per embedded video)
        targets = {ln.strip() for ln in removed_lines if isinstance(ln, str) and ln.strip()}
        if targets:
            doc = session.get(Document, chunk.document_id)
            if doc is not None:
                for field in ("text", "text_md"):
                    value = getattr(doc, field, None)
                    if not value:
                        continue
                    kept = [ln for ln in value.split("\n") if ln.strip() not in targets]
                    doc_lines_removed += value.count("\n") + 1 - len(kept)
                    setattr(doc, field, "\n".join(kept))
                changed = True
            # Lines propagated to the document but not caught by the chunk-text
            # diff (e.g. still present elsewhere in the chunk) — log those too
            already = set(manually_removed)
            manually_removed += [t for t in sorted(targets) if t not in already]

    if manually_removed:
        _log_removed_lines(
            session, document_id=chunk.document_id, run_id=chunk.run_id,
            chunk_id=chunk.id, lines=manually_removed, source="manual",
        )

    if "split_at_seg" in data:
        chunk.split_at_seg = data["split_at_seg"]
        changed = True

    if "split_first_type" in data:
        val = data["split_first_type"]
        if val and val not in ALLOWED_TYPES:
            return jsonify({"status": "error", "message": f"Invalid split_first_type: {val}"}), 400
        chunk.split_first_type = val or None
        changed = True

    if "split_second_type" in data:
        val = data["split_second_type"]
        if val and val not in ALLOWED_TYPES:
            return jsonify({"status": "error", "message": f"Invalid split_second_type: {val}"}), 400
        chunk.split_second_type = val or None
        changed = True

    if changed:
        chunk.prompt_versions = versions or None
        chunk.updated_at = datetime.utcnow()
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Failed to update chunk %d", chunk_id)
            return jsonify({"status": "error", "message": "DB error"}), 500

    return jsonify({
        "status": "success",
        "chunk": _chunk_to_dict(chunk),
        "document_lines_removed": doc_lines_removed,
    })


# ---------------------------------------------------------------------------
# API: POST /chunk/<chunk_id>/execute_split
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>", methods=["DELETE"])
def delete_noise_chunk(chunk_id: int):
    """Delete a REKLAMA/SZUM chunk from a run and close the position gap.

    This intentionally does not modify the source document. TEMAT chunks must
    be reclassified first, which protects substantive content from accidental
    deletion through the compact card action.

    Before deleting, the chunk's full original_text is queued as a
    DocumentRemovedLine (source=szum_chunk) — same pattern as apply_cleanup —
    so the noise pattern survives for cleaner-rule mining instead of vanishing
    with the row.
    """
    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")
    if chunk.type == "TEMAT":
        return jsonify({"status": "error", "message": "TEMAT chunks cannot be deleted"}), 400

    run_id = chunk.run_id
    removed_position = chunk.position
    sections = session.scalars(
        select(DocumentTopicSection).where(DocumentTopicSection.run_id == run_id)
    ).all()
    for section in sections:
        section.chunk_positions = [
            pos - 1 if pos > removed_position else pos
            for pos in (section.chunk_positions or [])
            if pos != removed_position
        ]

    try:
        _log_removed_lines(
            session, document_id=chunk.document_id, run_id=run_id,
            chunk_id=chunk.id, lines=[chunk.original_text], source="szum_chunk",
        )
        session.delete(chunk)
        session.flush()
        # Two-phase shift avoids collisions with a possible unique(run, position).
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.position > removed_position)
            .values(position=DocumentChunk.position + 10000)
        )
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.position > 10000)
            .values(position=DocumentChunk.position - 10001)
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to delete noise chunk %d", chunk_id)
        return jsonify({"status": "error", "message": "DB error"}), 500

    return jsonify({
        "status": "success", "deleted_chunk_id": chunk_id,
        "run_id": run_id, "removed_position": removed_position,
    })


@bp.route("/chunk/<int:chunk_id>/execute_split", methods=["POST"])
def execute_split(chunk_id: int):
    """Split a chunk into two.

    Body (JSON) — exactly one split point:
        split_at_seg      — absolute transcript segment index (transcript chunks)
        split_at_line     — line index in original_text; the line starts part B
                            (article chunks without segments)
        split_at_text     — text matched whitespace-tolerantly in original_text
                            (see _find_span_match); the match starts part B —
                            for a cut inside a segment/line too coarse-grained
                            for split_at_seg/split_at_line. Like split_at_line,
                            freezes both parts as plain text (seg_start/
                            seg_end null).
        split_first_type  — type for part before split: TEMAT | REKLAMA | SZUM
        split_second_type — type for part after split:  TEMAT | REKLAMA | SZUM

    Effect:
        - Deletes the original chunk
        - Inserts chunk A (before split) at original position
        - Inserts chunk B (after split) at original position + 1
        - Shifts all following chunks' positions by +1
    """
    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")

    data = request.get_json() or {}

    # Article editor: several marked line boundaries can be committed at once.
    # All resulting pieces default to TEMAT; callers may provide one type per
    # piece in split_types.
    split_at_lines = data.get("split_at_lines")
    if split_at_lines is not None:
        lines = (chunk.original_text or "").split("\n")
        if not isinstance(split_at_lines, list) or not all(isinstance(i, int) for i in split_at_lines):
            return jsonify({"status": "error", "message": "split_at_lines must be a list of integers"}), 400
        boundaries = sorted(set(split_at_lines))
        if not boundaries or boundaries[0] <= 0 or boundaries[-1] >= len(lines):
            return jsonify({"status": "error", "message": f"split_at_lines out of range (1..{len(lines) - 1})"}), 400
        part_types = data.get("split_types") or ["TEMAT"] * (len(boundaries) + 1)
        if (not isinstance(part_types, list) or len(part_types) != len(boundaries) + 1
                or any(t not in ALLOWED_TYPES for t in part_types)):
            return jsonify({"status": "error", "message": "split_types must contain one valid type per part"}), 400
        cuts = [0, *boundaries, len(lines)]
        texts = ["\n".join(lines[cuts[i]:cuts[i + 1]]).strip() for i in range(len(cuts) - 1)]
        if any(not text for text in texts):
            return jsonify({"status": "error", "message": "Every part must contain text"}), 400

        orig_pos, run_id, doc_id = chunk.position, chunk.run_id, chunk.document_id
        extra_positions = len(texts) - 1
        try:
            session.execute(
                sa_update(DocumentChunk)
                .where(DocumentChunk.run_id == run_id, DocumentChunk.position > orig_pos)
                .values(position=DocumentChunk.position + 10000)
            )
            session.execute(
                sa_update(DocumentChunk)
                .where(DocumentChunk.run_id == run_id, DocumentChunk.position > 10000)
                .values(position=DocumentChunk.position - 10000 + extra_positions)
            )
            session.delete(chunk)
            session.flush()
            created = []
            for offset, (text, part_type) in enumerate(zip(texts, part_types)):
                created_chunk = DocumentChunk(
                    run_id=run_id, document_id=doc_id, position=orig_pos + offset,
                    type=part_type, topic=None, original_text=text,
                    corrected_text=None, summary=None, seg_start=None, seg_end=None,
                    rewrite_ratio=None,
                    status="needs_reanalysis" if part_type == "TEMAT" else "approved",
                )
                session.add(created_chunk)
                created.append(created_chunk)
            session.flush()
            from library.cited_publications import refresh_document_cited_publications
            refresh_document_cited_publications(
                session, doc_id, created, replace_document=False,
            )
            session.commit()
            return jsonify({"status": "success", "chunks": [_chunk_to_dict(c) for c in created]})
        except Exception:
            session.rollback()
            logger.exception("Failed to multi-split chunk %d", chunk_id)
            return jsonify({"status": "error", "message": "DB error during split"}), 500

    # Allow split data from body OR from what's already stored on the chunk
    split_at = data.get("split_at_seg", chunk.split_at_seg)
    split_at_line = data.get("split_at_line")
    split_at_text = data.get("split_at_text")
    first_type = data.get("split_first_type", chunk.split_first_type)
    second_type = data.get("split_second_type", chunk.split_second_type)

    if first_type not in ALLOWED_TYPES:
        return jsonify({"status": "error", "message": f"Invalid split_first_type: {first_type}"}), 400
    if second_type not in ALLOWED_TYPES:
        return jsonify({"status": "error", "message": f"Invalid split_second_type: {second_type}"}), 400

    if split_at_text is not None:
        # Text-selection split (e.g. a transcript segment several sentences
        # long, where the only split points offered by seg/line granularity
        # don't land where the reviewer actually wants the cut). The matched
        # text becomes the start of part B. Like split_at_line, this freezes
        # the result as plain text (seg_start/seg_end null) — a text-based cut
        # can't be mapped back onto raw segment indices the way a whole-
        # segment split can.
        if not isinstance(split_at_text, str):
            return jsonify({"status": "error", "message": "split_at_text must be a non-empty string"}), 400
        original = chunk.original_text or ""
        match, marker, err = _find_span_match(original, split_at_text)
        if err:
            return jsonify({"status": "error", "message": err}), 400
        if _starts_mid_word(original, match, marker):
            return jsonify({"status": "error",
                            "message": "split point is in the middle of a word — "
                                       "extend the selection to a full word"}), 400
        text_a = original[:match.start()].strip()
        text_b = original[match.start():].strip()
        if not text_a or not text_b:
            return jsonify({"status": "error", "message": "Both parts must contain text"}), 400
        seg_a = (None, None)
        seg_b = (None, None)
        status_a = "needs_reanalysis" if first_type == "TEMAT" else "approved"
        status_b = "needs_reanalysis" if second_type == "TEMAT" else "approved"
    elif split_at_line is not None:
        # Line-based split (article chunks — no transcript segments)
        lines = (chunk.original_text or "").split("\n")
        try:
            split_at_line = int(split_at_line)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "split_at_line must be an integer"}), 400
        if not 0 < split_at_line < len(lines):
            return jsonify({"status": "error",
                            "message": f"split_at_line {split_at_line} out of range (1..{len(lines) - 1})"}), 400
        text_a = "\n".join(lines[:split_at_line]).strip()
        text_b = "\n".join(lines[split_at_line:]).strip()
        if not text_a or not text_b:
            return jsonify({"status": "error", "message": "Both parts must contain text"}), 400
        seg_a = (None, None)
        seg_b = (None, None)
        # Fresh TEMAT parts need new topic/summary; junk is auto-approved
        status_a = "needs_reanalysis" if first_type == "TEMAT" else "approved"
        status_b = "needs_reanalysis" if second_type == "TEMAT" else "approved"
    else:
        if split_at is None:
            return jsonify({"status": "error", "message": "split_at_seg or split_at_line required"}), 400

        seg_start = chunk.seg_start or 0
        seg_end = chunk.seg_end

        if not (seg_start <= split_at < (seg_end or split_at + 1)):
            return jsonify({"status": "error",
                            "message": f"split_at_seg {split_at} out of range [{seg_start}, {seg_end})"}), 400

        # Reconstruct text from raw transcript segments
        doc = session.get(Document, chunk.document_id)
        segments = _parse_segments(doc.text_raw if doc else None)

        def _text_from_segs(start: int, end: int | None) -> str:
            parts = []
            for seg in (segments[start:end] if segments else []):
                t = (seg.get("text") or "").strip()
                if t.startswith(">>"):
                    t = t[2:].strip()
                if t:
                    parts.append(t)
            return " ".join(parts)

        text_a = _text_from_segs(seg_start, split_at)
        text_b = _text_from_segs(split_at, seg_end)
        # _text_from_segs rebuilds from raw transcript segments, which know
        # nothing about spans a reviewer already cut with remove_span — reapply
        # them so a split doesn't resurrect already-removed ad text.
        for removed_span in chunk.removed_text_spans or []:
            text_a = re.sub(r"[ \t]{2,}", " ", text_a.replace(removed_span, "")).strip()
            text_b = re.sub(r"[ \t]{2,}", " ", text_b.replace(removed_span, "")).strip()
        seg_a = (seg_start, split_at)
        seg_b = (split_at, seg_end)
        status_a = "approved" if first_type in ("ZRODLA", "REKLAMA", "SZUM") else "pending"
        status_b = "needs_reanalysis" if second_type == "TEMAT" else "approved"

    orig_pos = chunk.position
    run_id = chunk.run_id
    doc_id = chunk.document_id
    removed_spans_snapshot = list(chunk.removed_text_spans or [])

    try:
        # Shift positions after orig_pos to a temp range to avoid unique constraint violation,
        # then back shifted by +1 (making room for chunk B).
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.position > orig_pos)
            .values(position=DocumentChunk.position + 10000)
        )
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == run_id, DocumentChunk.position > 10000)
            .values(position=DocumentChunk.position - 9999)
        )

        # Remove original chunk (its position is now free)
        session.delete(chunk)
        session.flush()

        chunk_a = DocumentChunk(
            run_id=run_id, document_id=doc_id, position=orig_pos,
            type=first_type, topic=None,
            original_text=text_a or "(brak tekstu)",
            corrected_text=None, summary=None,
            seg_start=seg_a[0], seg_end=seg_a[1],
            rewrite_ratio=None, status=status_a,
            removed_text_spans=removed_spans_snapshot,
        )

        chunk_b = DocumentChunk(
            run_id=run_id, document_id=doc_id, position=orig_pos + 1,
            type=second_type, topic=None,
            original_text=text_b or "(brak tekstu)",
            corrected_text=None, summary=None,
            seg_start=seg_b[0], seg_end=seg_b[1],
            rewrite_ratio=None, status=status_b,
            removed_text_spans=removed_spans_snapshot,
        )

        session.add(chunk_a)
        session.add(chunk_b)
        session.flush()
        from library.cited_publications import refresh_document_cited_publications
        refresh_document_cited_publications(
            session, doc_id, [chunk_a, chunk_b], replace_document=False,
        )
        session.commit()

        split_point = f"line {split_at_line}" if split_at_line is not None else f"seg {split_at}"
        logger.info("Split chunk %d at %s → chunks at pos %d and %d",
                    chunk_id, split_point, orig_pos, orig_pos + 1)

        return jsonify({
            "status": "success",
            "chunk_a": _chunk_to_dict(chunk_a),
            "chunk_b": _chunk_to_dict(chunk_b),
        })

    except Exception:
        session.rollback()
        logger.exception("Failed to execute split on chunk %d", chunk_id)
        return jsonify({"status": "error", "message": "DB error during split"}), 500


# ---------------------------------------------------------------------------
# API: POST /chunk/<chunk_id>/merge_with_next
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>/merge_with_next", methods=["POST"])
def merge_with_next(chunk_id: int):
    """Merge a chunk with the following one (inverse of execute_split).

    Concatenates texts, unions obsidian_note_paths, keeps the TEMAT type when
    either side is TEMAT, and marks the merged chunk needs_reanalysis so the
    topic/summary get refreshed. Positions after the removed chunk shift by -1.
    """
    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")

    next_chunk = session.scalar(
        select(DocumentChunk).where(
            DocumentChunk.run_id == chunk.run_id,
            DocumentChunk.position == chunk.position + 1,
        )
    )
    if next_chunk is None:
        return jsonify({"status": "error", "message": "Chunk has no successor to merge with"}), 400

    try:
        chunk.original_text = f"{chunk.original_text}\n\n{next_chunk.original_text}".strip()
        if chunk.corrected_text and next_chunk.corrected_text:
            chunk.corrected_text = f"{chunk.corrected_text}\n\n{next_chunk.corrected_text}".strip()
        else:
            chunk.corrected_text = None
        chunk.seg_end = next_chunk.seg_end
        if next_chunk.type == "TEMAT":
            chunk.type = "TEMAT"
        chunk.topic = None
        chunk.summary = None
        chunk.rewrite_ratio = None
        chunk.prompt_versions = None
        chunk.status = "needs_reanalysis"
        merged_paths = list(chunk.obsidian_note_paths or [])
        for p in next_chunk.obsidian_note_paths or []:
            if p not in merged_paths:
                merged_paths.append(p)
        chunk.obsidian_note_paths = merged_paths
        # Union removed_text_spans so SegmentsView keeps filtering both halves'
        # cut-out ad text after the merge widens the chunk's seg_start:seg_end range.
        merged_spans = list(chunk.removed_text_spans or [])
        for s in next_chunk.removed_text_spans or []:
            if s not in merged_spans:
                merged_spans.append(s)
        chunk.removed_text_spans = merged_spans
        chunk.updated_at = datetime.utcnow()

        removed_pos = next_chunk.position
        session.delete(next_chunk)
        session.flush()

        # Shift following positions down via temp range (unique constraint on run_id+position)
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == chunk.run_id, DocumentChunk.position > removed_pos)
            .values(position=DocumentChunk.position + 10000)
        )
        session.execute(
            sa_update(DocumentChunk)
            .where(DocumentChunk.run_id == chunk.run_id, DocumentChunk.position > 10000)
            .values(position=DocumentChunk.position - 10001)
        )
        from library.cited_publications import refresh_document_cited_publications
        refresh_document_cited_publications(
            session, chunk.document_id, [chunk], replace_document=False,
        )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to merge chunk %d with next", chunk_id)
        return jsonify({"status": "error", "message": "DB error during merge"}), 500

    logger.info("Merged chunk %d with its successor (pos %d)", chunk_id, removed_pos)
    return jsonify({"status": "success", "chunk": _chunk_to_dict(chunk)})


# ---------------------------------------------------------------------------
# API: POST /chunk/<chunk_id>/remove_span
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>/remove_span", methods=["POST"])
def remove_chunk_span(chunk_id: int):
    """Cut one exact substring out of a chunk's original_text — e.g. an ad
    spliced mid-sentence into a transcript segment, which is too fine-grained
    for line/segment removal or a full split.

    Deliberately leaves seg_start/seg_end untouched (unlike the line-split
    "article editor" path, which nulls them): the chunk keeps its video-chapter
    attribution, and for transcript chunks the frontend keeps rendering from
    live segments — SegmentsView filters removed_text_spans out of each
    segment's displayed text rather than switching to a frozen text view.

    Body (JSON): {"text": "<substring to remove — matched whitespace-tolerantly>"}
    """
    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")

    data = request.get_json(silent=True) or {}
    raw_span = data.get("text")
    if not isinstance(raw_span, str):
        return jsonify({"status": "error", "message": "text must be a non-empty string"}), 400

    original = chunk.original_text or ""
    match, span, err = _find_span_match(original, raw_span)
    if err:
        return jsonify({"status": "error", "message": err}), 400

    # Reject a cut that bisects a word at either edge (e.g. a selection off by
    # one character splices "Amer" + "adły" into "Ameradły") — word chars must
    # not be directly adjacent across the cut on either side.
    if _starts_mid_word(original, match, span) or _ends_mid_word(original, match, span):
        return jsonify({"status": "error",
                        "message": "selection cuts a word in half — extend it to full words"}), 400

    try:
        cleaned = original[:match.start()] + original[match.end():]
        # Cutting a span can leave the rest of the transcript hard-wrapped
        # around the seam; transcript chunks are flowing prose, so collapse
        # all whitespace rather than only the immediate seam.
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        chunk.original_text = cleaned
        spans = list(chunk.removed_text_spans or [])
        spans.append(span)
        chunk.removed_text_spans = spans
        if chunk.type == "TEMAT":
            chunk.status = "needs_reanalysis"
        chunk.updated_at = datetime.utcnow()
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Failed to remove span from chunk %d", chunk_id)
        return jsonify({"status": "error", "message": "DB error during span removal"}), 500

    logger.info("Removed a %d-char span from chunk %d", len(span), chunk_id)
    return jsonify({"status": "success", "chunk": _chunk_to_dict(chunk)})


# ---------------------------------------------------------------------------
# API: POST /chunk/<chunk_id>/analyze_source_relationships
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>/analyze_source_relationships", methods=["POST"])
def analyze_chunk_source_relationships(chunk_id: int):
    """Return LLM suggestions for a reviewer-selected, grounded source quote."""
    data = request.get_json(silent=True) or {}
    quote = data.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        return jsonify({"status": "error", "message": "quote must be non-empty text"}), 400
    quote = quote.strip()
    if len(quote) > 3000:
        return jsonify({"status": "error", "message": "quote must not exceed 3000 characters"}), 400

    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")
    source_text = chunk.corrected_text or chunk.original_text or ""
    if quote.casefold() not in source_text.casefold():
        return jsonify({"status": "error", "message": "quote must be selected from this chunk"}), 400
    run = session.get(DocumentAnalysisRun, chunk.run_id)
    if run is None:
        abort(404, f"Run {chunk.run_id} not found")

    try:
        from library.information_provenance import analyze_source_relationships
        from library.source_relationship_provenance import sign_proposals
        from library.llm_usage.context import llm_usage_context
        from library.db.models import DocumentInformationSource, DocumentOrganization, Organization
        source_names = session.scalars(select(DocumentInformationSource).where(
            DocumentInformationSource.document_id == run.document_id,
        )).all()
        organization_names = session.scalars(select(Organization.canonical_name).join(
            DocumentOrganization, DocumentOrganization.organization_id == Organization.id,
        ).where(DocumentOrganization.document_id == run.document_id)).all()
        cited_publication_names = session.scalars(select(CitedPublication.title).join(
            DocumentCitedPublication,
            DocumentCitedPublication.publication_id == CitedPublication.id,
        ).where(DocumentCitedPublication.document_id == run.document_id)).all()
        document = session.get(Document, run.document_id)
        publisher_names = {document.publisher.canonical_name} if document and document.publisher else set()
        candidates = sorted(
            {link.source.canonical_name for link in source_names}
            | set(organization_names)
            | {name for name in cited_publication_names if name}
            | publisher_names
        )
        warnings = []
        organization_count = session.scalar(select(func.count()).select_from(DocumentOrganization).where(
            DocumentOrganization.document_id == run.document_id,
        )) or 0
        if document is not None and document.entities_checked_at is None:
            warnings.append({
                "code": "ner_not_completed",
                "message": "Dla tego dokumentu nie wykonano NER; organizacje nie zasilają analizy relacji.",
            })
        elif organization_count == 0:
            warnings.append({
                "code": "ner_no_organizations",
                "message": "NER został wykonany, ale nie zapisał żadnej organizacji; relacje z EDF, AFP lub France24 mogą nie zostać wykryte.",
            })
        if len(candidates) < 2:
            return jsonify({
                "status": "error",
                "message": "Document has too few known sources or organizations for relationship analysis",
                "warnings": warnings,
            }), 400
        with llm_usage_context(document_id=run.document_id, analysis_run_id=run.id):
            relations = analyze_source_relationships(quote, run.model, candidates)
        sign_proposals(session, chunk.id, relations)
    except Exception:
        logger.exception("source relationship analysis failed for chunk %d", chunk_id)
        return jsonify({"status": "error", "message": "Source relationship analysis failed"}), 500
    return jsonify({
        "status": "success", "chunk_id": chunk_id, "quote": quote,
        "relations": relations, "warnings": warnings,
    })


@bp.route("/chunk/<int:chunk_id>/source_relationships", methods=["POST"])
def decide_chunk_source_relationship(chunk_id: int):
    """Persist a reviewer approval or rejection of one displayed proposal."""
    from library.db.models import DocumentSourceRelationship
    from library.source_relationship_provenance import FIELDS, applied_version

    data = request.get_json(silent=True) or {}
    relation, decision = data.get("relation"), data.get("decision")
    if decision not in {"approved", "rejected"} or not isinstance(relation, dict):
        return jsonify({"status": "error", "message": "Invalid relationship decision"}), 400
    if any(not relation.get(key) for key in FIELDS):
        return jsonify({"status": "error", "message": "Incomplete relationship"}), 400
    chunk = get_scoped_session().get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")
    source_text = chunk.corrected_text or chunk.original_text or ""
    evidence = str(relation["evidence_excerpt"]).strip()
    if evidence.casefold() not in source_text.casefold():
        return jsonify({"status": "error", "message": "Evidence must come from this chunk"}), 400
    session = get_scoped_session()
    run = session.get(DocumentAnalysisRun, chunk.run_id)
    row = session.scalar(select(DocumentSourceRelationship).where(
        DocumentSourceRelationship.document_id == run.document_id,
        DocumentSourceRelationship.subject_name == str(relation["subject"]).strip(),
        DocumentSourceRelationship.predicate == str(relation["predicate"]).strip(),
        DocumentSourceRelationship.object_name == str(relation["object"]).strip(),
        DocumentSourceRelationship.evidence_excerpt == evidence,
    ))
    version = applied_version(session, chunk.id, relation) if decision == "approved" else None
    if row is None:
        row = DocumentSourceRelationship(document_id=run.document_id, chunk_id=chunk.id,
            subject_name=str(relation["subject"]).strip(), predicate=str(relation["predicate"]).strip(),
            object_name=str(relation["object"]).strip(), evidence_excerpt=evidence,
            confidence=max(0, min(100, int(relation["confidence"]))), prompt_version=version,
            status=decision, decided_at=datetime.now())
        session.add(row)
    else:
        if version is None or relation["confidence"] != row.confidence:
            row.prompt_version = None
        row.status, row.decided_at = decision, datetime.now()
    session.commit()
    return jsonify({"status": "success", "id": row.id, "decision": row.status})


# ---------------------------------------------------------------------------
# API: POST /chunk/<chunk_id>/reanalyze
# ---------------------------------------------------------------------------

@bp.route("/chunk/<int:chunk_id>/reanalyze", methods=["POST"])
def reanalyze_chunk(chunk_id: int):
    """Re-run LLM analysis on a single chunk.

    Body (JSON): {"mode": "full"|"semantic"}
      full     — rewrite from original_text + summarize (default)
      semantic — classify + summarize from existing corrected_text (no rewrite)

    Updates: corrected_text, summary, type, topic, rewrite_ratio, status → pending.
    """
    mode = (request.get_json(silent=True) or {}).get("mode", "full")

    session = get_scoped_session()
    chunk = session.get(DocumentChunk, chunk_id)
    if chunk is None:
        abort(404, f"Chunk {chunk_id} not found")

    run = session.get(DocumentAnalysisRun, chunk.run_id)
    if run is None:
        abort(404, f"Run {chunk.run_id} not found")

    model = run.model

    speakers = run.speakers or []
    analyzed_state = (chunk.updated_at, chunk.original_text, chunk.corrected_text)

    semantic_only = run.mode != "article" and mode == "semantic" and bool((chunk.corrected_text or "").strip())
    try:
        if run.mode == "article":
            # Article runs have no rewrite step — always re-run classify+summarize
            text_to_analyze = chunk.original_text or ""
            if not text_to_analyze.strip():
                return jsonify({"status": "error", "message": "Chunk has no original_text to analyze"}), 400
            total = session.scalar(
                select(func.count()).select_from(DocumentChunk)
                .where(DocumentChunk.run_id == chunk.run_id)
            ) or 1
            from library.chunk_llm_analysis import analyze_article_chunk
            from library.llm_usage.context import llm_usage_context
            with llm_usage_context(document_id=run.document_id, analysis_run_id=run.id):
                result = analyze_article_chunk(text_to_analyze, model,
                                               position=chunk.position, total=total)
        elif semantic_only:
            from library.chunk_llm_analysis import analyze_chunk_semantic
            from library.llm_usage.context import llm_usage_context
            with llm_usage_context(document_id=run.document_id, analysis_run_id=run.id):
                result = analyze_chunk_semantic(chunk.corrected_text, model, speakers=speakers)
        else:
            text_to_analyze = chunk.original_text or ""
            if not text_to_analyze.strip():
                return jsonify({"status": "error", "message": "Chunk has no original_text to analyze"}), 400
            all_chunks = session.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.run_id == chunk.run_id)
                .order_by(DocumentChunk.position)
            ).all()
            from library.chunk_llm_analysis import analyze_chunk
            from library.llm_usage.context import llm_usage_context
            with llm_usage_context(document_id=run.document_id, analysis_run_id=run.id):
                result = analyze_chunk(text_to_analyze, model, position=chunk.position,
                                       total=len(all_chunks), speakers=speakers)
    except Exception:
        logger.exception("LLM call failed for chunk %d (mode=%s)", chunk_id, mode)
        return jsonify({"status": "error", "message": "LLM call failed"}), 500

    # Do not publish a result for a chunk that changed while the model ran.
    try:
        session.refresh(chunk, with_for_update=True)
    except InvalidRequestError:
        session.rollback()
        abort(404, f"Chunk {chunk_id} not found")
    if analyzed_state != (chunk.updated_at, chunk.original_text, chunk.corrected_text):
        session.rollback()
        return jsonify({"status": "error", "message": "Fragment zmienił się w czasie analizy."}), 409

    versions = dict(result.get("prompt_versions") or {})
    if semantic_only:
        corrected_version = (chunk.prompt_versions or {}).get("corrected_text")
        if corrected_version:
            versions["corrected_text"] = corrected_version
    else:
        chunk.corrected_text = result["corrected_text"] or None
    if semantic_only:
        paragraph_version = (chunk.prompt_versions or {}).get("paragraphization")
        if paragraph_version:
            versions["paragraphization"] = paragraph_version
    chunk.type = result["type"]
    chunk.topic = result["topic"] or None
    chunk.summary = result["summary"] or None
    chunk.rewrite_ratio = result["rewrite_ratio"]
    chunk.prompt_versions = versions or None
    chunk.status = "pending"
    chunk.updated_at = datetime.utcnow()

    try:
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("DB save failed for reanalyzed chunk %d", chunk_id)
        return jsonify({"status": "error", "message": "DB save failed"}), 500

    return jsonify({"status": "success", "chunk": _chunk_to_dict(chunk)})
