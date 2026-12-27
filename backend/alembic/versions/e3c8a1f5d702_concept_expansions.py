"""Polish and English expansions of a registry concept (FIMI)

Revision ID: e3c8a1f5d702
Revises: d7e1a4b9c362
Create Date: 2026-12-27 00:00:00.000000

The expansions are rows of ``concept_aliases`` marked with their language, so name detection, search and name
ownership cover them without a second code path.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e3c8a1f5d702"
down_revision: Union[str, None] = "d7e1a4b9c362"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("concept_aliases", sa.Column("expansion_lang", sa.String(2)))
    op.create_check_constraint(
        "ck_concept_aliases_expansion_lang", "concept_aliases", "expansion_lang IN ('pl', 'en')"
    )
    op.create_unique_constraint(
        "uq_concept_aliases_expansion", "concept_aliases", ["concept_id", "expansion_lang"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_concept_aliases_expansion", "concept_aliases", type_="unique")
    op.drop_constraint("ck_concept_aliases_expansion_lang", "concept_aliases", type_="check")
    op.drop_column("concept_aliases", "expansion_lang")
