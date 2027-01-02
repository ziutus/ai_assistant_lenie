"""Persuasion technique analyses and their findings.

Revision ID: a7e4c9b1d256
Revises: f2c6a8d1b937
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7e4c9b1d256"
down_revision = "f2c6a8d1b937"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_persuasion_analyses",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        sa.Column("fragments", sa.Integer, nullable=False),
        sa.Column("rejected_count", sa.Integer, nullable=False),
        sa.Column("usage_log_ids", postgresql.JSONB, nullable=False),
    )
    op.create_table(
        "document_persuasion_signals",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("analysis_id", sa.Integer,
                  sa.ForeignKey("document_persuasion_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("quote", sa.Text, nullable=False),
        sa.Column("signal_phrase", sa.String(200)),
        sa.Column("details", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(10), server_default="proposed", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')",
                           name="ck_document_persuasion_signals_status"),
    )
    for table, column in (("document_persuasion_analyses", "document_id"),
                          ("document_persuasion_signals", "analysis_id"),
                          ("document_persuasion_signals", "document_id")):
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    op.drop_table("document_persuasion_signals")
    op.drop_table("document_persuasion_analyses")
