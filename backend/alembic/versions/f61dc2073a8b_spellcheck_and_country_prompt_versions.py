"""Record prompt provenance on transcript corrections and country detection.

Revision ID: f61dc2073a8b
Revises: 2d7f9a4c8e15
"""

from alembic import op

revision = "f61dc2073a8b"
down_revision = "2d7f9a4c8e15"
branch_labels = None
depends_on = None

_TABLES = (
    "transcript_spellcheck_memory",
    "transcript_correction_applications",
    "country_detection_runs",
    "country_tag_decisions",
)


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS prompt_version VARCHAR(64)")
    op.execute("""
        INSERT INTO app_settings (key, value)
        VALUES ('transcript_spellcheck_proposal_signing_key',
                to_jsonb(gen_random_uuid()::text || gen_random_uuid()::text))
        ON CONFLICT (key) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM app_settings WHERE key = 'transcript_spellcheck_proposal_signing_key'")
    for table in reversed(_TABLES):
        op.drop_column(table, "prompt_version")
