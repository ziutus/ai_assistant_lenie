"""Add document_embeddings.index_version.

Lets a new splitting of the corpus be built next to the current one; search
reads one version (EMBEDDING_INDEX_VERSION, default 1). Existing rows become
version 1. A constant default does not rewrite the table.

Revision ID: e2b7c49a1d63
Revises: e3c8a1f5d702
"""

from alembic import op

revision = "e2b7c49a1d63"
down_revision = "e3c8a1f5d702"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '30s'")
    op.execute(
        "ALTER TABLE document_embeddings ADD COLUMN IF NOT EXISTS index_version smallint NOT NULL DEFAULT 1"
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '30s'")
    # Without the column every version would be searched together.
    op.execute("DELETE FROM document_embeddings WHERE index_version <> 1")
    op.execute("ALTER TABLE document_embeddings DROP COLUMN IF EXISTS index_version")
