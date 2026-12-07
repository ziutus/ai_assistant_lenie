"""Per-channel list of analysis stages run automatically after captions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d3b7f1a9c456"
down_revision = "a6c8e2f5b904"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("feed_sources", sa.Column("auto_analysis", postgresql.JSONB(), nullable=False,
                                           server_default=sa.text("'[]'::jsonb")))


def downgrade():
    op.drop_column("feed_sources", "auto_analysis")
