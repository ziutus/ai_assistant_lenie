"""Scheduled job that embeds new and changed links."""

import json

import sqlalchemy as sa
from alembic import op

revision = "e7b3a9c51f28"
down_revision = "c91f8e24b673"
branch_labels = None
depends_on = None

_BEFORE = (
    "type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest',"
    "'document_prepare','entity_enrichment','channel_auto_analysis','legacy_aws_pull','obsidian_reimport',"
    "'tool_candidate_detect','retention_sweep','model_catalog_check','whatsapp_sync','whatsapp_groups_sync',"
    "'gcp_ingest_pull','finish_chapter_analysis')"
)
_AFTER = _BEFORE[:-1] + ",'link_embedding')"


def upgrade():
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _AFTER)
    times = [f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (10, 25, 40, 55)]
    op.execute(sa.text(
        "INSERT INTO scheduled_tasks (id, enabled, timezone, times) "
        "VALUES ('link_embedding', TRUE, 'Europe/Warsaw', CAST(:times AS jsonb))"
    ).bindparams(times=json.dumps(times)))


def downgrade():
    op.execute("DELETE FROM scheduled_tasks WHERE id = 'link_embedding'")
    op.execute("DELETE FROM jobs WHERE type = 'link_embedding'")
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE)
