"""Give cookbook recipes their own document type.

They were 255 of the 260 ``text`` documents, so the type meant "recipe" in
practice and recipes filled semantic search results for unrelated questions.

Revision ID: d7e1a4b9c362
Revises: c5d9e2f4a817
"""

from alembic import op

revision = "d7e1a4b9c362"
down_revision = "c5d9e2f4a817"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO document_types (name) VALUES ('recipe') ON CONFLICT (name) DO NOTHING")
    op.execute(
        "UPDATE documents SET document_type = 'recipe' "
        "WHERE document_type = 'text' AND tags ~ '(^|,)przepis(,|$)'"
    )


def downgrade() -> None:
    op.execute("UPDATE documents SET document_type = 'text' WHERE document_type = 'recipe'")
    op.execute("DELETE FROM document_types WHERE name = 'recipe'")
