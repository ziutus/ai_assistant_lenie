"""Support historical countries without a contemporary map feature."""

import sqlalchemy as sa
from alembic import op

revision = "f8c2e4a6b901"
down_revision = "d7a3e5b19f84"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("countries") as batch:
        batch.drop_constraint("ck_countries_kind", type_="check")
        batch.alter_column("map_code", existing_type=sa.String(3), nullable=True)
        batch.add_column(sa.Column("aliases", sa.JSON()))
        batch.add_column(sa.Column("valid_from", sa.Date()))
        batch.add_column(sa.Column("valid_to", sa.Date()))
        batch.add_column(sa.Column("valid_from_precision", sa.String(5)))
        batch.add_column(sa.Column("valid_to_precision", sa.String(5)))
        batch.create_check_constraint(
            "ck_countries_kind", "entity_kind IN ('state', 'disputed', 'territory', 'historical')"
        )
        batch.create_check_constraint(
            "ck_countries_dates", "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to"
        )
    # Sources for the founding and the end of the monarchy:
    # https://germanhistorydocs.org/en/the-holy-roman-empire-1648-1815/prussia-is-proclaimed-a-kingdom-on-january-18-1701-1712
    # https://www.dhm.de/lemo/kapitel/weimarer-republik/revolution-191819/abdankung-wilhelms-ii
    op.execute("""
        INSERT INTO countries
            (slug, name_pl, entity_kind, aliases, valid_from, valid_to, valid_from_precision, valid_to_precision)
        VALUES
            ('krolestwo-prus', 'Królestwo Prus', 'historical',
             '["Prusy", "Königreich Preußen", "Kingdom of Prussia"]',
             '1701-01-01', '1918-12-31', 'year', 'year')
    """)


def downgrade():
    # Existing event and relation references restrict deletion. Any additional
    # historical countries also prevent the old kind constraint from returning.
    op.execute("DELETE FROM countries WHERE slug = 'krolestwo-prus' AND entity_kind = 'historical'")
    with op.batch_alter_table("countries") as batch:
        batch.drop_constraint("ck_countries_dates", type_="check")
        batch.drop_constraint("ck_countries_kind", type_="check")
        batch.create_check_constraint("ck_countries_kind", "entity_kind IN ('state', 'disputed', 'territory')")
        batch.alter_column("map_code", existing_type=sa.String(3), nullable=False)
        batch.drop_column("valid_to_precision")
        batch.drop_column("valid_from_precision")
        batch.drop_column("valid_to")
        batch.drop_column("valid_from")
        batch.drop_column("aliases")
