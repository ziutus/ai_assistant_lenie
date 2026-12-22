"""Record prompt provenance for transcript chunks and downstream results.

Revision ID: 7b9d1c4f6a82
Revises: c7e2a9f41b83
"""

from alembic import op
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB

revision = "7b9d1c4f6a82"
down_revision = "c7e2a9f41b83"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("document_chunks", "prompt_versions"),
    ("document_analysis_runs", "prompt_versions"),
    ("document_topic_sections", "prompt_versions"),
    ("documents", "chunk_prompt_versions"),
)


def upgrade() -> None:
    for table, column in _COLUMNS:
        op.add_column(table, Column(column, JSONB, nullable=True))


def downgrade() -> None:
    for table, column in reversed(_COLUMNS):
        op.drop_column(table, column)
