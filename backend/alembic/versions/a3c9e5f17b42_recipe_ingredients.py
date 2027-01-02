"""Structured recipe ingredients, one row per product, so a shopping list can sum them.

The recipe text stays untouched in ``documents``; these rows are derived from it and
can be rebuilt (``python -m library.recipe_ingredients --apply``).
"""

import sqlalchemy as sa
from alembic import op

revision = "a3c9e5f17b42"
down_revision = "f4c8a1d6b973"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recipe_ingredients",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.SmallInteger, nullable=False),
        sa.Column("item_no", sa.SmallInteger, nullable=False),
        sa.Column("raw_text", sa.Text, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Numeric(10, 3)),
        sa.Column("quantity_max", sa.Numeric(10, 3)),
        sa.Column("unit", sa.String(20)),
        sa.Column("grams", sa.Numeric(10, 1)),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("variant", sa.String(12), nullable=False, server_default="main"),
        sa.Column("optional", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("needs_review", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("review_reason", sa.String(200)),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "line_no", "item_no", name="uq_recipe_ingredients_line_item"),
        sa.CheckConstraint("variant IN ('main', 'alternative', 'wege')", name="ck_recipe_ingredients_variant"),
    )
    op.create_index("idx_recipe_ingredients_name", "recipe_ingredients", ["name"])


def downgrade():
    op.drop_table("recipe_ingredients")
