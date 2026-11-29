"""Office mentions resolved by vocabulary, dates and Wikidata."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "f19b2c8d430a"
down_revision = "e4b8c2a79061"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "document_office_mentions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chapter_position", sa.Integer(), nullable=False),
        sa.Column("phrase", sa.Text(), nullable=False),
        sa.Column("anchor_quote", sa.Text(), nullable=False),
        sa.Column("mention_hash", sa.String(64), nullable=False),
        sa.Column("office_code", sa.String(40), nullable=False),
        sa.Column("country_slug", sa.String(80)),
        sa.Column("manual_year", sa.Integer()),
        sa.Column("reference_year", sa.Integer()),
        sa.Column("reference_date", sa.Date()),
        sa.Column("time_basis", sa.String(30), nullable=False),
        sa.Column("evidence", sa.Text()),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="SET NULL")),
        sa.Column("person_name", sa.Text()),
        sa.Column("wikidata_qid", sa.String(20)),
        sa.Column("candidates", JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(12), nullable=False, server_default="proposed"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "chapter_position", "mention_hash", name="uq_office_mention"),
        sa.CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_office_status"),
    )


def downgrade():
    op.drop_table("document_office_mentions")
