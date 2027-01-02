"""Add the gcp_ingest_pull job type and its schedule (ADR-042)."""

from alembic import op

revision = "a7f3c9d1e5b2"
down_revision = "d3914f78ab25"
branch_labels = None
depends_on = None

_BEFORE = (
    "type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest',"
    "'document_prepare','entity_enrichment','legacy_aws_pull','obsidian_reimport','tool_candidate_detect',"
    "'retention_sweep','whatsapp_sync','whatsapp_groups_sync','model_catalog_check','channel_auto_analysis')"
)
_AFTER = _BEFORE[:-1] + ",'gcp_ingest_pull')"


def upgrade():
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _AFTER)
    # Enabled from the start: without a key configured the job does nothing.
    op.execute("""
        INSERT INTO scheduled_tasks (id, enabled, timezone, times)
        VALUES ('gcp_ingest_pull', TRUE, 'Europe/Warsaw', '["05:10", "17:10"]'::jsonb)
        ON CONFLICT (id) DO NOTHING
    """)


def downgrade():
    op.execute("DELETE FROM scheduled_tasks WHERE id = 'gcp_ingest_pull'")
    op.execute("DELETE FROM jobs WHERE type = 'gcp_ingest_pull'")
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE)
