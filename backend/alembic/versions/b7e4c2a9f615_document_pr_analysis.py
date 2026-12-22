"""Add on-request document PR analyses and the special-task model flag.

Revision ID: b7e4c2a9f615
Revises: a5d3c8e1f704
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "b7e4c2a9f615"
down_revision = "a5d3c8e1f704"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_models", sa.Column("special_tasks", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(
        "UPDATE llm_models SET special_tasks = true WHERE model_id IN "
        "('openrouter/anthropic/claude-sonnet-5.5', 'openrouter/anthropic/claude-fable-5.2')"
    )
    op.create_table(
        "document_pr_analyses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reference_date", sa.Date(), nullable=False),
        sa.Column("reference_date_source", sa.String(20), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("rejected_count", sa.Integer(), nullable=False),
        sa.Column("usage_log_id", sa.Integer()),
    )
    op.create_index("ix_document_pr_analyses_document_id", "document_pr_analyses", ["document_id"])
    op.create_table(
        "document_pr_signals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "analysis_id", sa.Integer(), sa.ForeignKey("document_pr_analyses.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("code", sa.String(40)),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("details", JSONB(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="proposed"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('version_conflict', 'technique', 'absent_actor')",
                           name="ck_document_pr_signals_kind"),
        sa.CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_document_pr_signals_status"),
    )
    op.create_index("ix_document_pr_signals_document_id", "document_pr_signals", ["document_id"])
    op.create_index("ix_document_pr_signals_analysis_id", "document_pr_signals", ["analysis_id"])


def downgrade() -> None:
    op.drop_table("document_pr_signals")
    op.drop_table("document_pr_analyses")
    op.drop_column("llm_models", "special_tasks")
