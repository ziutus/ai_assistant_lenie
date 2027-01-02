"""Recipes put on a week's shopping list without a day in the meal plan."""

import sqlalchemy as sa
from alembic import op

revision = "f2c6a8d1b937"
down_revision = "d4f1a7c93e28"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "shopping_dishes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("week", sa.Date, nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("portions", sa.Numeric(4, 2), nullable=False, server_default="1"),
        sa.Column("wege", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("week", "document_id", name="uq_shopping_dishes_week_document"),
    )


def downgrade():
    op.drop_table("shopping_dishes")
