"""Bielik 11B v3.2 replaces v3.0, which CloudFerro switches off at the end of 2026.

Adds the new model and its price (EUR per 1M tokens, CloudFerro price list checked 2026-12-11) and marks v3.0
``deprecated`` with its retirement date.

Revision ID: e7a3c9d15b24
Revises: b5e2a8c4d197
"""

from alembic import op

revision = "e7a3c9d15b24"
down_revision = "b5e2a8c4d197"
branch_labels = None
depends_on = None

OLD_MODEL = "Bielik-11B-v3.0-Instruct"
NEW_MODEL = "Bielik-11B-v3.2-Instruct"
NEW_LABEL = "Bielik 11B v3.2 (CloudFerro)"
RETIRES_ON = "2026-12-31"


def upgrade() -> None:
    op.execute(f"""
        INSERT INTO llm_models (model_id, label, provider, external, verified, status, context_length)
        VALUES ('{NEW_MODEL}', '{NEW_LABEL}', 'cloudferro', false, true, 'active', 32768)
        ON CONFLICT (model_id) DO NOTHING
    """)
    op.execute(f"""
        UPDATE llm_models SET status = 'deprecated', retires_on = DATE '{RETIRES_ON}'
        WHERE model_id = '{OLD_MODEL}' AND status = 'active'
    """)
    op.execute(f"""
        INSERT INTO llm_pricing (pricing_version, provider, model, pricing_mode, input_price_per_million,
                                 output_price_per_million, currency, effective_from, notes)
        SELECT 'cloudferro-bielik-v32-2026-12-11', 'cloudferro', '{NEW_MODEL}', 'per_token', 0.20, 0.30, 'EUR',
               DATE '2026-12-11', 'Cennik CloudFerro sprawdzony 2026-12-11.'
        WHERE NOT EXISTS (SELECT 1 FROM llm_pricing WHERE provider = 'cloudferro' AND model = '{NEW_MODEL}'
                          AND effective_to IS NULL)
    """)


def downgrade() -> None:
    op.execute("UPDATE llm_usage_logs SET pricing_version = NULL "
               "WHERE pricing_version = 'cloudferro-bielik-v32-2026-12-11'")
    op.execute("DELETE FROM llm_pricing WHERE pricing_version = 'cloudferro-bielik-v32-2026-12-11'")
    op.execute(f"DELETE FROM llm_models WHERE model_id = '{NEW_MODEL}'")
    op.execute(f"UPDATE llm_models SET status = 'active', retires_on = NULL WHERE model_id = '{OLD_MODEL}'")
