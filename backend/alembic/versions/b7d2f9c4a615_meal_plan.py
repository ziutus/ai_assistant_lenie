"""Weekly meal plan, shopping list marks and merged product names."""

import sqlalchemy as sa
from alembic import op

revision = "b7d2f9c4a615"
down_revision = "a3c9e5f17b42"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "meal_plan_entries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("meal", sa.String(30), nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("portions", sa.Numeric(4, 2), nullable=False, server_default="1"),
        sa.Column("wege", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("date", "meal", name="uq_meal_plan_entries_date_meal"),
    )
    op.create_table(
        "shopping_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("week", sa.Date, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("checked", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("own", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("week", "name", name="uq_shopping_items_week_name"),
    )
    op.create_table(
        "ingredient_aliases",
        sa.Column("alias", sa.String(200), primary_key=True),
        sa.Column("canonical", sa.String(200), nullable=False),
    )


def downgrade():
    op.drop_table("ingredient_aliases")
    op.drop_table("shopping_items")
    op.drop_table("meal_plan_entries")
