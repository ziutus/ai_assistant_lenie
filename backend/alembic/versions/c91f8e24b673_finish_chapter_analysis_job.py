"""Queue chapter analysis completion and correlate its usage records."""

import sqlalchemy as sa
from alembic import op

revision = "c91f8e24b673"
down_revision = "e2b7c49a1d63"
branch_labels = None
depends_on = None

_BEFORE = (
    "type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest',"
    "'document_prepare','entity_enrichment','legacy_aws_pull','obsidian_reimport','tool_candidate_detect',"
    "'retention_sweep','whatsapp_sync','whatsapp_groups_sync','model_catalog_check','channel_auto_analysis',"
    "'gcp_ingest_pull')"
)
_AFTER = _BEFORE[:-1] + ",'finish_chapter_analysis')"


def upgrade():
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _AFTER)
    op.add_column("llm_usage_logs", sa.Column("queue_job_id", sa.String(32)))
    op.create_foreign_key("fk_llm_usage_logs_queue_job", "llm_usage_logs", "jobs",
                          ["queue_job_id"], ["id"], ondelete="SET NULL")
    op.create_index("idx_llm_usage_logs_queue_job", "llm_usage_logs", ["queue_job_id"])


def downgrade():
    op.drop_index("idx_llm_usage_logs_queue_job", table_name="llm_usage_logs")
    op.drop_constraint("fk_llm_usage_logs_queue_job", "llm_usage_logs", type_="foreignkey")
    op.drop_column("llm_usage_logs", "queue_job_id")
    op.execute("DELETE FROM jobs WHERE type = 'finish_chapter_analysis'")
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE)
