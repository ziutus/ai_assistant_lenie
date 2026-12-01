"""Store empty chapter-scoped mention evidence as SQL NULL, not JSON null.

Revision ID: c7f4a1e83b52
Revises: ab41d72e9c63
"""

from alembic import op

revision = "c7f4a1e83b52"
down_revision = "ab41d72e9c63"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "UPDATE document_entities SET scoped_mentions = NULL WHERE jsonb_typeof(scoped_mentions) = 'null'"
    )


def downgrade():
    pass  # JSON null and SQL NULL mean the same to the application.
