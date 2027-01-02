"""Borderline persuasion findings.

Revision ID: c8f2a5d1e947
Revises: a7e4c9b1d256
"""

from alembic import op

revision = "c8f2a5d1e947"
down_revision = "a7e4c9b1d256"
branch_labels = None
depends_on = None

TABLE = "document_persuasion_signals"
CONSTRAINT = "ck_document_persuasion_signals_status"


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, "status IN ('proposed', 'confirmed', 'rejected', 'borderline')")


def downgrade() -> None:
    op.execute(f"DELETE FROM {TABLE} WHERE status = 'borderline'")
    op.drop_constraint(CONSTRAINT, TABLE, type_="check")
    op.create_check_constraint(CONSTRAINT, TABLE, "status IN ('proposed', 'confirmed', 'rejected')")
