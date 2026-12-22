"""Record the prompt versions of standalone chapter analysis results.

Revision ID: a6e31b7d4c92
Revises: e7a52f0b3d19
"""

from alembic import op

revision = "a6e31b7d4c92"
down_revision = "e7a52f0b3d19"
branch_labels = None
depends_on = None

_TABLES = ("document_events", "document_time_periods", "document_information_sources")


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS prompt_version VARCHAR(64)")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_column(table, "prompt_version")
