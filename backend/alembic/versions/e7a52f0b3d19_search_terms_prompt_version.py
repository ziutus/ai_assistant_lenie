"""Record the prompt version of generated document search terms.

Revision ID: e7a52f0b3d19
Revises: c6f3a8e1d902
"""

from alembic import op

revision = "e7a52f0b3d19"
down_revision = "c6f3a8e1d902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS search_terms_prompt_version VARCHAR(64)")


def downgrade() -> None:
    op.drop_column("documents", "search_terms_prompt_version")
