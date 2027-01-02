"""Keep the model proposal with a "wrong analysis" mark on a timeline entry.

Revision ID: c5f1a8d3b7e2
Revises: e3c8a1f5d702
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "c5f1a8d3b7e2"
down_revision = "e3c8a1f5d702"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_events", sa.Column("review_details", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_events", "review_details")
