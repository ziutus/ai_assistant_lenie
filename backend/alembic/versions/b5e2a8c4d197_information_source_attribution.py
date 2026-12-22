"""How a document attributes a cited source: anonymous, official, leaked document, unspecified."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b5e2a8c4d197"
down_revision = "d3b7f1a9c456"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("document_information_sources", sa.Column("attribution", sa.String(20), nullable=True))
    op.add_column("document_information_sources", sa.Column("attribution_counts", postgresql.JSONB(), nullable=True))
    op.add_column("document_information_sources", sa.Column("attribution_method", sa.String(10), nullable=True))


def downgrade():
    op.drop_column("document_information_sources", "attribution_method")
    op.drop_column("document_information_sources", "attribution_counts")
    op.drop_column("document_information_sources", "attribution")
