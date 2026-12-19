"""world events: series and parent events (ADR-034 event families)

Revision ID: a6f2c9d4e718
Revises: e4b7c2a91f35
"""

import sqlalchemy as sa
from alembic import op

revision = "a6f2c9d4e718"
down_revision = "e4b7c2a91f35"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("geo_events", sa.Column("parent_id", sa.Integer(), nullable=True))
    op.add_column("geo_events", sa.Column("is_series", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_foreign_key("fk_geo_events_parent_id", "geo_events", "geo_events", ["parent_id"], ["id"],
                          ondelete="SET NULL")
    op.create_index("ix_geo_events_parent_id", "geo_events", ["parent_id"])
    op.create_check_constraint("ck_geo_events_parent", "geo_events",
                               "parent_id IS NULL OR (parent_id <> id AND NOT is_series)")


def downgrade() -> None:
    op.drop_constraint("ck_geo_events_parent", "geo_events", type_="check")
    op.drop_index("ix_geo_events_parent_id", table_name="geo_events")
    op.drop_constraint("fk_geo_events_parent_id", "geo_events", type_="foreignkey")
    op.drop_column("geo_events", "parent_id")
    op.drop_column("geo_events", "is_series")
