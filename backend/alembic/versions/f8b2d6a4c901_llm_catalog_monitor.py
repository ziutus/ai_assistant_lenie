"""Persist provider catalogs and schedule a daily check."""

import sqlalchemy as sa
from alembic import op

revision = "f8b2d6a4c901"
down_revision = "e7a3c9d15b24"
branch_labels = None
depends_on = None

_BEFORE = (
    "type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest',"
    "'document_prepare','entity_enrichment','legacy_aws_pull','obsidian_reimport','tool_candidate_detect',"
    "'retention_sweep','whatsapp_sync','whatsapp_groups_sync')"
)


def upgrade():
    op.create_table(
        "llm_catalog_providers",
        sa.Column("provider", sa.String(50), primary_key=True),
        sa.Column("baseline_at", sa.DateTime()),
        sa.Column("last_checked_at", sa.DateTime()),
        sa.Column("last_success_at", sa.DateTime()),
        sa.Column("last_error", sa.Text()),
    )
    op.create_table(
        "llm_catalog_models",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(50), nullable=False),
        sa.Column("model_id", sa.String(255), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("missing_since", sa.DateTime()),
        sa.Column("deprecation_date", sa.Date()),
        sa.Column("input_price_per_million", sa.Numeric(12, 6)),
        sa.Column("output_price_per_million", sa.Numeric(12, 6)),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("context_length", sa.Integer()),
        sa.Column("acknowledged_at", sa.DateTime()),
        sa.UniqueConstraint("provider", "model_id", name="uq_llm_catalog_provider_model"),
    )
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE[:-1] + ",'model_catalog_check')")
    op.execute("""INSERT INTO scheduled_tasks (id, enabled, timezone, times)
        VALUES ('model_catalog_check', TRUE, 'Europe/Warsaw', '["04:15"]'::jsonb)""")


def downgrade():
    op.execute("DELETE FROM scheduled_tasks WHERE id = 'model_catalog_check'")
    op.execute("DELETE FROM jobs WHERE type = 'model_catalog_check'")
    op.drop_constraint("ck_jobs_type", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_type", "jobs", _BEFORE)
    op.drop_table("llm_catalog_models")
    op.drop_table("llm_catalog_providers")
