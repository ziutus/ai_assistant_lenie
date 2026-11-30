"""Per-document automatic country detection LLM mode."""

from alembic import op
import sqlalchemy as sa

revision = "c7e2a906b841"
down_revision = "f19b2c8d430a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("country_llm_mode", sa.String(6), nullable=True))
    op.create_check_constraint("ck_documents_country_llm_mode", "documents",
                               "country_llm_mode IN ('none', 'local', 'remote')")


def downgrade():
    op.drop_constraint("ck_documents_country_llm_mode", "documents", type_="check")
    op.drop_column("documents", "country_llm_mode")
