"""Record the prompt versions of standalone tone and tone span results.

Revision ID: e14c8b7d2a65
Revises: a6e31b7d4c92
"""

import sqlalchemy as sa
from alembic import op

revision = "e14c8b7d2a65"
down_revision = "a6e31b7d4c92"
branch_labels = None
depends_on = None

_TABLES = ("document_tones", "document_tone_spans")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("prompt_version", sa.String(64), nullable=True))


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_column(table, "prompt_version")
