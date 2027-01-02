"""What the nightly sweep removes and, more importantly, what it must keep (real SQLite DELETEs)."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from library.db.models import DocumentRelationshipRemoval, ExternalServiceEvent, Job
from library.operational_retention import delete_expired_operational_rows

NOW = datetime(2026, 12, 26, 3, 45, tzinfo=timezone.utc)


def engine_with_tables():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        # Only the columns the statements touch; the real schema uses PostgreSQL types.
        conn.execute(text("CREATE TABLE jobs (id TEXT PRIMARY KEY, type TEXT, status TEXT, "
                          "created_at TIMESTAMP, finished_at TIMESTAMP)"))
        conn.execute(text("CREATE TABLE document_relationship_removals (id INTEGER PRIMARY KEY, "
                          "removal_reason TEXT, removed_at TIMESTAMP)"))
        conn.execute(text("CREATE TABLE external_service_events (id INTEGER PRIMARY KEY, occurred_at TIMESTAMP)"))
    return engine


def test_removes_only_expired_history():
    engine = engine_with_tables()
    jobs = [
        ("expired", "whatsapp_sync", "done", 40),
        ("recent", "whatsapp_sync", "done", 5),
        ("failed", "whatsapp_sync", "failed", 40),
        ("queued", "whatsapp_sync", "queued", 40),
        ("only-one-of-type", "model_catalog_check", "done", 40),
        ("prepare", "document_prepare", "done", 40),
        ("analysis", "channel_auto_analysis", "done", 40),
        ("enrichment", "entity_enrichment", "done", 40),
    ]
    removals = [(1, "ner_refresh", 100), (2, "ner_refresh", 10), (3, "entity_editor_delete", 100)]
    events = [(1, 100), (2, 10)]
    stamp = "%Y-%m-%d %H:%M:%S.%f"

    def ago(days):
        return (NOW - timedelta(days=days)).strftime(stamp)

    with engine.begin() as conn:
        for job_id, job_type, status, days in jobs:
            conn.execute(text("INSERT INTO jobs VALUES (:i, :t, :s, :c, :c)"),
                         {"i": job_id, "t": job_type, "s": status, "c": ago(days)})
        for row_id, reason, days in removals:
            conn.execute(text("INSERT INTO document_relationship_removals VALUES (:i, :r, :d)"),
                         {"i": row_id, "r": reason, "d": ago(days)})
        for row_id, days in events:
            conn.execute(text("INSERT INTO external_service_events VALUES (:i, :d)"), {"i": row_id, "d": ago(days)})

    counts = delete_expired_operational_rows(session_factory=lambda: Session(engine), now=NOW)

    assert counts == {"jobs": 1, "ner_removals": 1, "service_events": 1}
    with Session(engine) as session:
        assert set(session.scalars(select(Job.id))) == {job[0] for job in jobs} - {"expired"}
        assert set(session.scalars(select(DocumentRelationshipRemoval.id))) == {2, 3}
        assert set(session.scalars(select(ExternalServiceEvent.id))) == {2}
