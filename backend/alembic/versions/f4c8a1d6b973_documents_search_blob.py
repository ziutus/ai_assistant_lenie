"""Stored, trigram-indexed text for the lexical leg of search.

The lexical query unaccented every document on every request (about 9 s for 70M characters).
"""

from alembic import op

revision = "f4c8a1d6b973"
down_revision = "e7b3a9c51f28"
branch_labels = None
depends_on = None


def upgrade():
    # IMMUTABLE wrapper: unaccent() itself is only STABLE and cannot feed a generated column.
    op.execute("""
        CREATE OR REPLACE FUNCTION public.lenie_search_blob(
            title text, tags text, search_terms text, note text, text_md text, body text)
        RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
            SELECT public.unaccent('public.unaccent'::regdictionary,
                coalesce(title, '') || ' ' || coalesce(tags, '') || ' ' || coalesce(search_terms, '') || ' ' ||
                coalesce(note, '') || ' ' || coalesce(nullif(text_md, ''), body, ''))
        $$
    """)
    op.execute("""
        ALTER TABLE documents ADD COLUMN search_blob text GENERATED ALWAYS AS
            (public.lenie_search_blob(title, tags, search_terms, note, text_md, text)) STORED
    """)
    op.execute("CREATE INDEX idx_documents_search_blob_trgm ON documents USING gin (search_blob public.gin_trgm_ops)")


def downgrade():
    op.execute("DROP INDEX IF EXISTS idx_documents_search_blob_trgm")
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS search_blob")
    op.execute("DROP FUNCTION IF EXISTS public.lenie_search_blob(text, text, text, text, text, text)")
