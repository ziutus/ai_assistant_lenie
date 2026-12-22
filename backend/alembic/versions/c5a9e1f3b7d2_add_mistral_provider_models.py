"""Mistral 5 Flash and Nano called directly at Mistral, with their prices.

Prices are USD per 1M tokens from docs.mistral.ai/inference/pricing, checked 2026-12-20.

Revision ID: c5a9e1f3b7d2
Revises: b4d9e2a7c1f6
"""

from alembic import op

revision = "c5a9e1f3b7d2"
down_revision = "b4d9e2a7c1f6"
branch_labels = None
depends_on = None

CONTEXT_LENGTH = 1048576
MAX_OUTPUT_TOKENS = 262144
# (model_id, label, input price, output price, pricing_version: unique per llm_pricing row)
MODELS = (
    ("mistral/mistral-5-flash", "Mistral 5 Flash (Mistral)", "0.21", "0.60", "mistral-5-flash-2026-12-20"),
    ("mistral/mistral-5-nano", "Mistral 5 Nano (Mistral)", "0.105", "0.30", "mistral-5-nano-2026-12-20"),
)


def upgrade() -> None:
    for model_id, label, input_price, output_price, pricing_version in MODELS:
        op.execute(f"""
            INSERT INTO llm_models (model_id, label, provider, external, verified, status, context_length,
                                    max_output_tokens, added_on)
            VALUES ('{model_id}', '{label}', 'mistral', true, false, 'active', {CONTEXT_LENGTH}, {MAX_OUTPUT_TOKENS}, DATE '2026-12-20')
            ON CONFLICT (model_id) DO NOTHING
        """)
        op.execute(f"""
            INSERT INTO llm_pricing (pricing_version, provider, model, pricing_mode, input_price_per_million,
                                     output_price_per_million, currency, effective_from, notes)
            SELECT '{pricing_version}', 'mistral', '{model_id}', 'per_token', {input_price}, {output_price}, 'USD',
                   DATE '2026-12-20', 'Cennik Mistral sprawdzony 2026-12-20.'
            WHERE NOT EXISTS (SELECT 1 FROM llm_pricing WHERE provider = 'mistral' AND model = '{model_id}'
                              AND effective_to IS NULL)
        """)


def downgrade() -> None:
    for model_id, *_, pricing_version in MODELS:
        op.execute(f"UPDATE llm_usage_logs SET pricing_version = NULL WHERE pricing_version = '{pricing_version}'")
        op.execute(f"DELETE FROM llm_pricing WHERE pricing_version = '{pricing_version}'")
        op.execute(f"DELETE FROM llm_models WHERE model_id = '{model_id}'")
