"""Stages of the text analysis marked as done by hand.

Revision ID: d7a3e5b19f84
Revises: c4e1a7f9d352
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d7a3e5b19f84"
down_revision = "c4e1a7f9d352"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "documents", sa.Column("analysis_progress_marks", postgresql.JSONB(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("documents", "analysis_progress_marks")
