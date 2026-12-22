"""Record prompt provenance for entity resolution and context classification."""

from alembic import op

revision = "35be9240c8f1"
down_revision = "f61dc2073a8b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE document_entities ADD COLUMN IF NOT EXISTS prompt_evidence JSONB")
    op.execute("ALTER TABLE document_persons ADD COLUMN IF NOT EXISTS prompt_version VARCHAR(64)")
    op.execute("ALTER TABLE ner_context_classifications ADD COLUMN IF NOT EXISTS prompt_version VARCHAR(64)")
    op.execute("ALTER TABLE ner_context_classifications ADD COLUMN IF NOT EXISTS confirmation_prompt_version VARCHAR(64)")


def downgrade() -> None:
    op.drop_column("ner_context_classifications", "confirmation_prompt_version")
    op.drop_column("ner_context_classifications", "prompt_version")
    op.drop_column("document_persons", "prompt_version")
    op.drop_column("document_entities", "prompt_evidence")
