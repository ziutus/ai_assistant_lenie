"""Record which segmentation prompts shaped a document's text.

Revision ID: 2d7f9a4c8e15
Revises: 7b9d1c4f6a82
"""

from alembic import op

revision = "2d7f9a4c8e15"
down_revision = "7b9d1c4f6a82"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS segmentation_prompt_versions JSONB")


def downgrade() -> None:
    op.drop_column("documents", "segmentation_prompt_versions")
