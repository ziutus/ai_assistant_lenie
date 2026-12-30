"""Temporary probe of ADR-043 stage 4; never merged."""

import sqlalchemy as sa
from alembic import op

revision = "e5a1c3f9b204"
down_revision = "b7d2f9c4a615"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("slot_migration_probe", sa.Column("id", sa.Integer, primary_key=True))


def downgrade() -> None:
    op.drop_table("slot_migration_probe")
