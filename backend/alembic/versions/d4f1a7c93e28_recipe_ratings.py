"""Per-person recipe ratings: like / dislike and a comment."""

import sqlalchemy as sa
from alembic import op

revision = "d4f1a7c93e28"
down_revision = "b7d2f9c4a615"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recipe_ratings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("liked", sa.Boolean),
        sa.Column("comment", sa.Text),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "user_id", name="uq_recipe_ratings_document_user"),
    )


def downgrade():
    op.drop_table("recipe_ratings")
