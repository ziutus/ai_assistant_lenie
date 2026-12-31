"""PostgreSQL-backed worker for feed and document jobs."""

import argparse
import datetime as dt
import logging
import os
import time
from zoneinfo import ZoneInfo
from sqlalchemy import text, select
from library import deploy_slot
from library.db.engine import get_session
from library.db.models import Job, ScheduledTask
from library.feed_monitor_service import run_check
from library.job_queue import claim, finish, heartbeat, recover_stale, enqueue, retry
from library.job_queue import JOB_TYPES
from library.host_admission import HostAdmissionGate

logger = logging.getLogger("lenie.worker")
logging.basicConfig(level=logging.INFO)
LOCK_KEY = 918273645
HEARTBEAT_PATH = "/tmp/lenie-worker-heartbeat"


def execute(session, job: Job, *, storage=None, work_dir: str = "/app/work") -> dict:
    if job.type == "link_embedding":
        from library.link_embeddings import execute_link_embedding

        return execute_link_embedding(session, job)
    if job.type == "model_catalog_check":
        from library.llm_catalog_monitor import check_catalogs

        return check_catalogs(session)
    if job.type == "retention_sweep":
        from library.llm_usage.payloads import delete_expired_llm_payloads
        from library.browse_events import delete_expired_browse_events
        from library.search.audit_repository import delete_expired_interpretations
        from library.operational_retention import delete_expired_operational_rows
        from library.search.trace import delete_expired_traces

        return {**delete_expired_operational_rows(),
                "browse_events": delete_expired_browse_events(),
                "interpretations": delete_expired_interpretations(),
                "search_traces": delete_expired_traces(),
                "llm_payloads": delete_expired_llm_payloads()}
    if job.type in {"feed_check", "feed_check_all"}:
        # A manual check imports new items of auto_import feeds right away instead of waiting for feed_daily;
        # captions stay in feed_daily (one fetch takes ~45 s).
        from library.feed_monitor_service import run_auto_import

        feed_source_id = job.parameters.get("feed_source_id") if job.type == "feed_check" else None
        check = run_check(feed_source_id)
        heartbeat(session, job.id, {"phase": "check", **check})
        return {**check, "import": run_auto_import(feed_source_id)}
    if job.type == "feed_auto_import":
        from library.feed_monitor_service import run_auto_import

        return run_auto_import(job.parameters.get("feed_source_id"))
    if job.type == "feed_daily":
        check = run_check()
        heartbeat(session, job.id, {"phase": "check", **check})
        from library.feed_monitor_service import run_auto_import, run_caption_fetch

        imported = run_auto_import()
        heartbeat(session, job.id, {"phase": "import", **imported})
        from library.feed_retention import expire_saved_items

        # Before the (long) caption fetch: "Może kiedyś" items past their retention period go to skipped.
        expired = expire_saved_items(session)
        heartbeat(session, job.id, {"phase": "expire", "expired": expired["expired"]})
        captions = run_caption_fetch(on_progress=lambda progress: heartbeat(session, job.id, progress))
        return {"check": check, "import": imported, "expired": expired, "captions": captions}
    if job.type == "content_group_suggest":
        from library.content_group_suggestion_service import execute_suggestion_job

        return execute_suggestion_job(session, job)
    if job.type == "document_prepare":
        if storage is None:
            from library.config_loader import load_config
            from library.storage import storage_from_config

            storage = storage_from_config(load_config())
        from library.document_processing_service import execute_document_prepare

        return execute_document_prepare(session, job, storage, work_dir)
    if job.type == "entity_enrichment":
        from library.entity_enrichment_service import execute_entity_enrichment

        return execute_entity_enrichment(session, job)
    if job.type == "channel_auto_analysis":
        from library.channel_auto_analysis import execute_channel_auto_analysis

        return execute_channel_auto_analysis(session, job)
    if job.type == "finish_chapter_analysis":
        from library.finish_chapter_analysis import execute_finish_chapter_analysis

        return execute_finish_chapter_analysis(session, job)
    if job.type == "obsidian_reimport":
        from library.obsidian_reimport_service import execute_obsidian_reimport

        return execute_obsidian_reimport(session, job)
    if job.type == "whatsapp_groups_sync":
        from library.whatsapp_groups_service import execute_whatsapp_groups_sync

        return execute_whatsapp_groups_sync(session, job)
    if job.type == "whatsapp_sync":
        from library.whatsapp_sync_service import execute_whatsapp_sync

        return execute_whatsapp_sync(session, job)
    if job.type == "tool_candidate_detect":
        from library.tool_candidate_detection_service import execute_tool_candidate_detect

        return execute_tool_candidate_detect(session, job)
    if job.type == "legacy_aws_pull":
        from library.config_loader import load_config
        from library.legacy_aws_pull_service import LegacyAwsPullService
        from library.storage import storage_from_config

        cfg = load_config()
        return LegacyAwsPullService(session, storage or storage_from_config(cfg), cfg).run(job.parameters)
    if job.type == "gcp_ingest_pull":
        from library.config_loader import load_config
        from library.gcp_ingest_pull_service import GcpIngestPullService
        from library.storage import storage_from_config

        cfg = load_config()
        return GcpIngestPullService(session, storage or storage_from_config(cfg), cfg).run(job.parameters)
    raise ValueError("unsupported job")


def handle_job_failure(
    session, job: Job, exc: Exception, *, terminal_status: str = "failed", result: dict | None = None,
) -> None:
    """Record a failed attempt before scheduling its retry."""
    error = str(exc)[:2000]
    if job.type == "finish_chapter_analysis":
        session.rollback()
        if job.attempt < job.max_attempts:
            retry(session, job, after_failure=True)
        else:
            finish(session, job, "failed", error="Worker could not finish chapter analysis")
        return
    if job.attempt < job.max_attempts:
        # retry() deliberately accepts only a failed job.  Without this
        # transition a partial bridge error left the job stuck as running.
        finish(session, job, "failed", error=error)
        retry(session, job)
    else:
        if result is None:
            finish(session, job, terminal_status, error=error)
        else:
            finish(session, job, terminal_status, result=result, error=error)


def scheduler(session, now: dt.datetime) -> None:
    for task in session.scalars(select(ScheduledTask)).all():
        if not task.enabled or not _is_due(task, now):
            continue
        if task.id in {"feed_daily", "retention_sweep", "model_catalog_check"}:
            local = now.astimezone(ZoneInfo(task.timezone))
            enqueue(session, task.id, idempotency_key=f"{task.id}:{local.date().isoformat()}")
        elif task.id in {"legacy_aws_pull", "gcp_ingest_pull"}:
            _schedule_cloud_pull(session, now, task)
        elif task.id == "obsidian_reimport":
            _schedule_obsidian_reimport(session, now, task)
        elif task.id in {"whatsapp_sync", "whatsapp_groups_sync", "link_embedding"}:
            # Same once-per-minute idempotency guard as obsidian_reimport above.
            local = now.astimezone(ZoneInfo(task.timezone)).replace(second=0, microsecond=0)
            enqueue(session, task.id, idempotency_key=f"{task.id}:{local.strftime('%Y-%m-%dT%H:%M%z')}")


def _is_due(task: ScheduledTask, now: dt.datetime) -> bool:
    """Return whether ``now`` falls in one of the task's configured local minutes."""
    try:
        local = now.astimezone(ZoneInfo(task.timezone))
        times = {(int(value.split(":", 1)[0]), int(value.split(":", 1)[1])) for value in task.times}
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid schedule for {task.id}") from exc
    return (local.hour, local.minute) in times


def _schedule_cloud_pull(session, now: dt.datetime, task: ScheduledTask) -> None:
    """Create at most one bridge job per cloud source for each configured local schedule minute."""
    local = now.astimezone(ZoneInfo(task.timezone)).replace(second=0, microsecond=0)
    active = session.scalar(
        select(Job.id).where(
            Job.type == task.id,
            Job.status.in_(("queued", "running", "cancel_requested")),
        ).limit(1)
    )
    if active is not None:
        return
    enqueue(
        session,
        task.id,
        idempotency_key=f"{task.id}:{local.strftime('%Y-%m-%dT%H:%M%z')}",
    )


def _schedule_obsidian_reimport(session, now: dt.datetime, task: ScheduledTask) -> None:
    """Enqueue at most one obsidian_reimport job per scheduled minute.

    A run that finishes well within the 5-minute interval (the common case:
    a hash-based skip of every unchanged note takes seconds, not minutes)
    used to leave _is_due() true and no job "active" for the rest of that
    same minute, so the main loop's zero-sleep-between-jobs claim() re-armed
    it immediately -- firing continuously for ~60s instead of once per
    schedule tick. Same idempotency_key guard as _schedule_cloud_pull
    fixes it: at most one job is ever created for a given local minute,
    regardless of how fast it completes.
    """
    local = now.astimezone(ZoneInfo(task.timezone)).replace(second=0, microsecond=0)
    enqueue(
        session,
        "obsidian_reimport",
        idempotency_key=f"obsidian_reimport:{local.strftime('%Y-%m-%dT%H:%M%z')}",
    )


def _start_obsidian_watcher() -> None:
    """Best-effort: a missing/misconfigured vault must not prevent the
    coordinator from starting the rest of the job loop -- the daily
    scheduled full scan still covers reimport even with no live watcher."""
    try:
        from pathlib import Path

        from library.config_loader import load_config
        from library.obsidian_reimport_service import PILOT_SUBFOLDERS
        from library.obsidian_sync_config import load_sync_folders
        from library.obsidian_vault_watcher import start_watcher

        cfg = load_config()
        vault_path = Path(cfg.get("OBSIDIAN_VAULT_PATH", "/app/obsidian-vault"))
        # The folder list is read once here; changing OBSIDIAN_SYNC_SUBFOLDERS
        # needs a worker restart (the watcher's inotify watches are fixed).
        start_watcher(get_session, vault_path, load_sync_folders(cfg, fallback=PILOT_SUBFOLDERS))
    except Exception:
        logger.exception("failed to start obsidian vault watcher")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--healthcheck", action="store_true")
    parser.add_argument(
        "--types",
        default="feed_check,feed_check_all,feed_auto_import,feed_daily,content_group_suggest,entity_enrichment,channel_auto_analysis,finish_chapter_analysis,obsidian_reimport,tool_candidate_detect,retention_sweep,model_catalog_check,whatsapp_sync,whatsapp_groups_sync,link_embedding",
        help="comma-separated job types handled by this worker",
    )
    parser.add_argument("--scheduler", action="store_true")
    args = parser.parse_args()
    allowed_types = {value.strip() for value in args.types.split(",") if value.strip()}
    unsupported = allowed_types - JOB_TYPES
    if not allowed_types or unsupported:
        parser.error(f"invalid worker types: {sorted(unsupported) or 'empty list'}")
    deploy_slot.check_worker(allowed_types, args.scheduler)
    session = get_session()
    heartbeat_path = os.getenv("WORKER_HEARTBEAT_PATH", HEARTBEAT_PATH)
    if args.healthcheck:
        session.execute(text("SELECT 1"))
        try:
            age = time.time() - os.path.getmtime(heartbeat_path)
            if age > float(os.getenv("WORKER_HEALTH_MAX_AGE_SECONDS", "30")):
                raise RuntimeError("worker heartbeat is stale")
        except FileNotFoundError as exc:
            raise RuntimeError("worker heartbeat is missing") from exc
        session.close()
        return 0
    coordinator = args.scheduler
    if (
        coordinator
        and session.execute(select(text("pg_try_advisory_lock(:key)")).params(key=LOCK_KEY)).scalar() is not True
    ):
        logger.error("another worker owns the coordinator lock")
        return 1
    storage = None
    from library.config_loader import load_config

    config = load_config()
    admission_gate = HostAdmissionGate(config)
    work_dir = os.getenv("DOCUMENT_WORK_DIR", "/app/work")
    if "document_prepare" in allowed_types:
        from library.storage import storage_from_config

        storage = storage_from_config(config)
        work_dir = config.get("DOCUMENT_WORK_DIR") or work_dir
    if coordinator and "obsidian_reimport" in allowed_types:
        _start_obsidian_watcher()
    while True:
        with open(heartbeat_path, "a", encoding="utf-8"):
            os.utime(heartbeat_path, None)
        # A slot worker is the only one on its database and has no coordinator to requeue its jobs.
        if coordinator or deploy_slot.slot_id():
            recover_stale(session)
        if coordinator:
            scheduler(session, dt.datetime.now(dt.timezone.utc))
        decision = admission_gate.evaluate()
        if not decision.allowed:
            logger.warning("job claim deferred reason=%s sleep=%ss", decision.reason, decision.sleep_seconds)
            time.sleep(decision.sleep_seconds)
            continue
        job = claim(session, allowed_types)
        if job is None:
            time.sleep(5)
            continue
        started = time.monotonic()
        logger.info("job start id=%s type=%s attempt=%s", job.id, job.type, job.attempt)
        try:
            if job.status == "cancel_requested":
                finish(session, job, "cancelled")
                continue
            result = execute(session, job, storage=storage, work_dir=work_dir)
            finish(session, job, "done", result=result)
        except Exception as exc:
            from library.document_processing_service import DocumentJobCancelled
            from library.entity_enrichment_service import EntityEnrichmentCriticalError

            if isinstance(exc, DocumentJobCancelled):
                finish(session, job, "cancelled", error=str(exc))
                continue
            if isinstance(exc, EntityEnrichmentCriticalError):
                details = exc.job_result(int(job.parameters.get("document_id", 0)))
                if exc.requires_manual_intervention:
                    finish(session, job, "needs_intervention", result=details, error=str(exc)[:2000])
                else:
                    handle_job_failure(
                        session, job, exc,
                        terminal_status="needs_intervention", result=details,
                    )
                continue
            logger.exception("job failed id=%s", job.id)
            handle_job_failure(session, job, exc)
        logger.info("job end id=%s elapsed=%.2fs", job.id, time.monotonic() - started)


if __name__ == "__main__":
    raise SystemExit(main())
