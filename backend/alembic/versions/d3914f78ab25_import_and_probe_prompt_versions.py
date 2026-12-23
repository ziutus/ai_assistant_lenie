"""Retain prompt provenance for private workflows, book imports and composed requests."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d3914f78ab25"
down_revision = "bf20a6c379d1"
branch_labels = None
depends_on = None

_JSON_COLUMNS = (
    ("addresses", "review_prompt_versions"),
    ("documents", "footnote_marker_decisions"),
    ("llm_usage_logs", "prompt_dependencies"),
)
_LABEL_COLUMNS = (
    ("contact_photos", "classification_prompt_version"),
    ("document_images", "recipe_match_prompt_version"),
)


def upgrade():
    for table, field in _JSON_COLUMNS:
        op.add_column(table, sa.Column(field, sa.JSON().with_variant(JSONB(), "postgresql")), if_not_exists=True)
    for table, field in _LABEL_COLUMNS:
        op.add_column(table, sa.Column(field, sa.String(64)), if_not_exists=True)


def downgrade():
    for table, field in reversed(_LABEL_COLUMNS + _JSON_COLUMNS):
        op.drop_column(table, field)
