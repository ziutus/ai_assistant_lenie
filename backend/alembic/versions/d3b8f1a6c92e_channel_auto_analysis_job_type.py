"""Allow channel_auto_analysis jobs (the type was added to the code without the constraint)."""

from alembic import op

revision = "d3b8f1a6c92e"
down_revision = "c7a19e4b620d"
branch_labels = None
depends_on = None

_BEFORE = (
    "type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest',"
    "'document_prepare','entity_enrichment','legacy_aws_pull','obsidian_reimport','tool_candidate_detect',"
    "'retention_sweep','whatsapp_sync','whatsapp_groups_sync','model_catalog_check')"
)
_AFTER = _BEFORE[:-1] + ",'channel_auto_analysis')"


def upgrade():
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _AFTER)


def downgrade():
    op.execute("DELETE FROM jobs WHERE type = 'channel_auto_analysis'")
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE)
