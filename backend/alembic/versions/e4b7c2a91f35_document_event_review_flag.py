"""A reader can mark a timeline entry as wrongly analysed, for a later fix.

Revision ID: e4b7c2a91f35
Revises: e9c4a7b2d815
"""

import sqlalchemy as sa
from alembic import op

revision = "e4b7c2a91f35"
down_revision = "e9c4a7b2d815"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_events", sa.Column("review_requested_at", sa.DateTime(), nullable=True))
    op.add_column("document_events", sa.Column("review_comment", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_events", "review_comment")
    op.drop_column("document_events", "review_requested_at")
