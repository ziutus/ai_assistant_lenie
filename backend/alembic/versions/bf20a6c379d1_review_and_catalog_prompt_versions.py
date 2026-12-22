"""Record prompt provenance for reviewed proposals and tool detection."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "bf20a6c379d1"
down_revision = "c6a9f205d7e4"
branch_labels = None
depends_on = None

_REVIEW_TABLES = (
    "document_entities",
    "persons",
    "organizations",
    "place_profiles",
    "geo_events",
    "tool_recommendations",
)
_DETECTION_TABLES = ("tool_candidates", "tool_recommendation_evidence")


def upgrade():
    for table in _REVIEW_TABLES:
        op.add_column(table, sa.Column("review_prompt_versions", sa.JSON().with_variant(JSONB(), "postgresql")),
                      if_not_exists=True)
    for table in _DETECTION_TABLES:
        op.add_column(table, sa.Column("prompt_version", sa.String(64)), if_not_exists=True)


def downgrade():
    for table in reversed(_DETECTION_TABLES):
        op.drop_column(table, "prompt_version")
    for table in reversed(_REVIEW_TABLES):
        op.drop_column(table, "review_prompt_versions")
