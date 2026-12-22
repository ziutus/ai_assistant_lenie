"""Record the prompt version of selected control-question answers.

Revision ID: 4c6a9f2d8b71
Revises: e14c8b7d2a65
"""

import sqlalchemy as sa
from alembic import op

revision = "4c6a9f2d8b71"
down_revision = "e14c8b7d2a65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_control_answers", sa.Column("prompt_version", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("document_control_answers", "prompt_version")
