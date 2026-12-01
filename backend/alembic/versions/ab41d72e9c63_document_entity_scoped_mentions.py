"""Chapter-scoped organization mention evidence.

Revision ID: ab41d72e9c63
Revises: e6a3d920bf75
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "ab41d72e9c63"
down_revision = "e6a3d920bf75"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("document_entities", sa.Column("scoped_mentions", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("document_entities", "scoped_mentions")
