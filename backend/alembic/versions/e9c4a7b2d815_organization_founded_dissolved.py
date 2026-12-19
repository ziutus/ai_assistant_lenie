"""Founding and end-of-activity dates of organizations.

Revision ID: e9c4a7b2d815
Revises: d3b8f1a6c92e
"""

import sqlalchemy as sa
from alembic import op

revision = "e9c4a7b2d815"
down_revision = "d3b8f1a6c92e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Partial ISO dates: often only the year is known.
    op.add_column("organizations", sa.Column("founded_on", sa.String(10)))
    op.add_column("organizations", sa.Column("dissolved_on", sa.String(10)))


def downgrade() -> None:
    op.drop_column("organizations", "dissolved_on")
    op.drop_column("organizations", "founded_on")
