"""Expiry of operational rows that would otherwise grow without limit (part of ``retention_sweep``).

Only history nobody reads back is removed. ``jobs`` is limited to an explicit list of high-volume types:
other types (``document_prepare``, ``channel_auto_analysis``) use a finished row's ``idempotency_key`` to
know the work was done, and ``entity_enrichment`` shows it as the document's status. The newest finished
job of each type is always kept because the schedule view shows it. Manual removals and repairs in
``document_relationship_removals`` are kept; only the rows written by an automatic NER refresh expire.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from library.db.engine import get_session
from library.db.models import DocumentRelationshipRemoval, ExternalServiceEvent, Job

JOB_DAYS = 30
NER_REMOVAL_DAYS = 90
SERVICE_EVENT_DAYS = 90

EXPIRING_JOB_TYPES = (
    "whatsapp_sync",
    "whatsapp_groups_sync",
    "obsidian_reimport",
    "legacy_aws_pull",
    "gcp_ingest_pull",
    "content_group_suggest",
    "retention_sweep",
    "model_catalog_check",
    "link_embedding",
)


def delete_expired_operational_rows(*, session_factory=get_session, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    naive = now.astimezone(timezone.utc).replace(tzinfo=None)  # the two audit tables store naive UTC
    newest = (
        select(Job.id, func.row_number().over(partition_by=Job.type, order_by=Job.created_at.desc()).label("rank"))
        .where(Job.status == "done")
        .subquery()
    )
    statements = {
        "jobs": delete(Job).where(
            Job.status == "done",
            Job.type.in_(EXPIRING_JOB_TYPES),
            Job.finished_at < now - timedelta(days=JOB_DAYS),
            Job.id.not_in(select(newest.c.id).where(newest.c.rank == 1)),
        ),
        "ner_removals": delete(DocumentRelationshipRemoval).where(
            DocumentRelationshipRemoval.removal_reason == "ner_refresh",
            DocumentRelationshipRemoval.removed_at < naive - timedelta(days=NER_REMOVAL_DAYS),
        ),
        "service_events": delete(ExternalServiceEvent).where(
            ExternalServiceEvent.occurred_at < naive - timedelta(days=SERVICE_EVENT_DAYS),
        ),
    }
    with session_factory() as session:
        counts = {
            name: session.execute(statement.execution_options(synchronize_session=False)).rowcount
            for name, statement in statements.items()
        }
        session.commit()
    return counts
