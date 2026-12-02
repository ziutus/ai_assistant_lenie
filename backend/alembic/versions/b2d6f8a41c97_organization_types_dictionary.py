"""organization types: a dictionary table and a foreign key instead of free text

Revision ID: b2d6f8a41c97
Revises: c7f4a1e83b52
Create Date: 2026-12-02 00:00:00.000000

``organizations.organization_type`` was a free-text ``String(30)`` filled by hand, by seed migrations and by importers,
so the same kind of body appeared as ``military``, ``siły zbrojne`` and ``armia (historyczna)``. This creates the
dictionary ``organization_types`` (code, Polish label, description, order), maps every value in use onto a code and
only then adds the foreign key. Known spellings go to their code (``_LEGACY``); a value nobody mapped is NOT dropped:
it becomes a new dictionary row (code slugified from the text, label = the original text) so a reviewer can merge it
later (``POST /organization_types/<code>/merge``). Blank strings become NULL. The downgrade drops the key, the index
and the table and leaves the codes in the column (they are valid free text).
"""
import re
import unicodedata
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2d6f8a41c97"
down_revision: Union[str, None] = "c7f4a1e83b52"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = "fk_organizations_organization_type"
_INDEX = "ix_organizations_organization_type"

# (code, label, sort_order, description) — the same data as organization_type_store.SEED_TYPES, copied on purpose:
# a migration must keep working when the application code changes later.
_SEED = (
    ("country", "Państwo", 10, "Byt reprezentujący państwo; niesie tożsamość kraj-*."),
    ("state_body", "Instytucja państwowa", 20, "Ministerstwa, urzędy, agencje rządowe."),
    ("international_org", "Organizacja międzynarodowa", 25, "NATO, ONZ, UE i podobne."),
    ("armed_forces", "Siły zbrojne", 30, "Armie i rodzaje sił zbrojnych państwa."),
    ("military_unit", "Jednostka wojskowa", 35, "Konkretny związek, pułk, brygada, dywizja."),
    ("special_unit", "Jednostka specjalna", 36, "Wojska specjalne i podobne, np. SSO, Prymary."),
    ("intelligence_service", "Służba specjalna / wywiad", 37, "Wywiad, kontrwywiad, służby bezpieczeństwa."),
    ("composite_formation", "Formacja zbiorcza", 38,
     "Termin zbiorczy grupujący kilka jednostek, np. „ukraińskie siły specjalne”."),
    ("paramilitary", "Formacja paramilitarna / milicja", 40, "Milicje i formacje poza regularną armią."),
    ("private_military", "Prywatna firma wojskowa", 45, "Najemnicy działający jako firma."),
    ("political", "Partia / ruch / blok polityczny", 50, "Partie, ruchy i bloki polityczne."),
    ("company", "Firma", 60, "Przedsiębiorstwa i spółki."),
    ("media", "Media", 70, "Redakcje, stacje, portale, agencje prasowe."),
    ("ngo", "Organizacja pozarządowa", 80, "Fundacje, stowarzyszenia, organizacje non-profit."),
    ("research", "Instytut badawczy / uczelnia", 90, "Instytuty, think tanki, uczelnie."),
    ("other", "Inne", 9999, None),
)

# Spellings found in the registry (and used by seed migrations / importers) -> dictionary code, compared lower-cased.
_LEGACY = {
    "country": "country",
    "media": "media",
    "agency": "state_body",
    "państwo / instytucja": "state_body",
    "military": "military_unit",
    "jednostka wojskowa (hist.)": "military_unit",
    "siły zbrojne": "armed_forces",
    "armia (historyczna)": "armed_forces",
    "milicja / formacja zbrojna": "paramilitary",
    "formacja paramilitarna": "paramilitary",
    "prywatna firma wojskowa": "private_military",
    "partia / ruch polityczny": "political",
    "blok polityczny": "political",
    "company": "company",
    "firma": "company",
    "firma górnicza": "company",
    "firma naftowo-gazowa": "company",
    "ngo": "ngo",
    "research institute": "research",
}


def _slug(text: str) -> str:
    # "ł" has no decomposition, so NFKD alone would drop it ("zażółć" -> "zazoc").
    folded = unicodedata.normalize("NFKD", text.lower().replace("ł", "l")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")
    if not slug or not slug[0].isalpha():
        slug = "typ_" + slug
    return slug[:30].rstrip("_") or "typ"


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "organization_types",
        sa.Column("code", sa.String(30), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("description", sa.String(300), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="100"),
    )
    insert = sa.text(
        "INSERT INTO organization_types (code, label, description, sort_order) VALUES (:c, :l, :d, :o)"
    )
    for code, label, order, description in _SEED:
        bind.execute(insert, {"c": code, "l": label, "d": description, "o": order})

    bind.execute(sa.text("UPDATE organizations SET organization_type = NULL WHERE btrim(organization_type) = ''"))
    codes = {row[0] for row in bind.execute(sa.text("SELECT code FROM organization_types"))}
    in_use = [row[0] for row in bind.execute(sa.text(
        "SELECT DISTINCT organization_type FROM organizations WHERE organization_type IS NOT NULL"))]
    for value in in_use:
        stripped = value.strip()
        target = stripped if stripped in codes else _LEGACY.get(stripped.lower())
        if target is None:
            base = target = _slug(stripped)
            suffix = 2
            while target in codes:
                tail = f"_{suffix}"
                target = base[: 30 - len(tail)] + tail
                suffix += 1
            bind.execute(insert, {"c": target, "l": stripped[:80], "d": None, "o": 500})
            codes.add(target)
        if target != value:
            bind.execute(
                sa.text("UPDATE organizations SET organization_type = :t WHERE organization_type = :v"),
                {"t": target, "v": value},
            )

    op.create_index(_INDEX, "organizations", ["organization_type"])
    op.create_foreign_key(
        _FK, "organizations", "organization_types", ["organization_type"], ["code"], ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(_FK, "organizations", type_="foreignkey")
    op.drop_index(_INDEX, table_name="organizations")
    op.drop_table("organization_types")
