"""Where a registry event's cited passage sits in its document: chapter and character offset.

``chapter_position`` is numbered like ``/ner/:id`` (0 = preamble or a text without ``##`` headings) and
``char_offset`` is the start of the quote in ``documents.text`` (not ``text_md``, which the reader shows).
Both are nullable: a quote that cannot be found stays unanchored.

Revision ID: a5d3c8e1f704
Revises: d6b2f8a4c1e7
"""

from alembic import op

revision = "a5d3c8e1f704"
down_revision = "d6b2f8a4c1e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE geo_event_sources ADD COLUMN IF NOT EXISTS chapter_position INTEGER")
    op.execute("ALTER TABLE geo_event_sources ADD COLUMN IF NOT EXISTS char_offset INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE geo_event_sources DROP COLUMN IF EXISTS char_offset")
    op.execute("ALTER TABLE geo_event_sources DROP COLUMN IF EXISTS chapter_position")
