"""Add the product family registry without backfilling document mentions."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f8b42d1a739c"
down_revision: Union[str, None] = "a5d3c8e1f704"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="SET NULL")),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("trim(name) <> ''", name="ck_products_name"),
    )
    op.create_index("ix_products_parent_id", "products", ["parent_id"])
    op.create_table(
        "product_aliases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("name_key", sa.Text(), nullable=False),
        sa.Column("search_key", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("name_key", name="uq_product_aliases"),
        sa.CheckConstraint("name_key <> ''", name="ck_product_aliases_key"),
    )
    op.create_table(
        "product_mention_links",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name_key", sa.Text(), nullable=False),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="confirmed"),
        sa.Column("decided_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("decided_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "name_key", "product_id", name="uq_product_mention_links"),
        sa.CheckConstraint("status IN ('confirmed', 'rejected')", name="ck_product_mention_links_status"),
    )
    op.create_index("idx_product_mention_links_product", "product_mention_links", ["product_id", "status"])
    op.create_index("idx_product_mention_links_name", "product_mention_links", ["name_key"])


def downgrade() -> None:
    op.drop_table("product_mention_links")
    op.drop_table("product_aliases")
    op.drop_table("products")
