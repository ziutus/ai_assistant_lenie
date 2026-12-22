"""Add platform channels for knowledge sources."""

import sqlalchemy as sa
from alembic import op

revision = "c7a19e4b620d"
down_revision = "f8b2d6a4c901"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "source_channels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("discovery_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("external_id", sa.String(200)),
        sa.Column("url", sa.Text()),
        sa.Column("is_paid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("subscribed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("platform IN ('youtube', 'spotify', 'patronite', 'website', 'other')",
                           name="ck_source_channels_platform"),
        sa.CheckConstraint("url IS NULL OR url ~* '^https?://'", name="ck_source_channels_url"),
        sa.UniqueConstraint("platform", "external_id", name="uq_source_channels_platform_external_id"),
        sa.UniqueConstraint("platform", "name", name="uq_source_channels_platform_name"),
    )


def downgrade():
    op.drop_table("source_channels")
