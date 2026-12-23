"""Record prompt provenance for typed decisions, source links and relationship evidence."""

from alembic import op

revision = "c6a9f205d7e4"
down_revision = "35be9240c8f1"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("external_service_events", "prompt_version", "VARCHAR(64)"),
    ("document_information_sources", "attribution_prompt_version", "VARCHAR(64)"),
    ("document_source_relationships", "prompt_version", "VARCHAR(64)"),
    ("entity_relation_evidence", "verification_prompt_version", "VARCHAR(64)"),
    ("entity_relation_evidence", "verified", "BOOLEAN"),
)


def upgrade() -> None:
    for table, column, kind in _COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")


def downgrade() -> None:
    for table, column, _ in reversed(_COLUMNS):
        op.drop_column(table, column)
