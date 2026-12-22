"""Add birth and death dates to the person registry."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c7e2a9f41b83"
down_revision: Union[str, None] = "c6f3a8e1d902"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("persons", sa.Column("birth_date", sa.String(12)))
    op.add_column("persons", sa.Column("death_date", sa.String(12)))


def downgrade() -> None:
    op.drop_column("persons", "death_date")
    op.drop_column("persons", "birth_date")
