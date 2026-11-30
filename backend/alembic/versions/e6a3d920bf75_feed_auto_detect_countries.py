"""Opt-in country detection after channel captions."""

from alembic import op
import sqlalchemy as sa

revision = "e6a3d920bf75"
down_revision = "c7e2a906b841"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("feed_sources", sa.Column("auto_detect_countries", sa.Boolean(),
                                           nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("feed_sources", "auto_detect_countries")
