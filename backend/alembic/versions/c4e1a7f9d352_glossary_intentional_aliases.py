"""Mark channel glossary aliases that the author says on purpose.

Revision ID: c4e1a7f9d352
Revises: b2d6f8a41c97
"""

import sqlalchemy as sa
from alembic import op

revision = "c4e1a7f9d352"
down_revision = "b2d6f8a41c97"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ner_channel_glossary",
        sa.Column("intentional_aliases", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("ner_channel_glossary", "intentional_aliases")
