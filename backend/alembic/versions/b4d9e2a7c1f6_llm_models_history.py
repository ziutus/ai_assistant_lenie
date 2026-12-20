"""llm_models keeps its history: when a model was added to Lenie and when it was withdrawn.

``created_at`` is only the day the row was written (mostly the day the table was created), so both dates are separate
columns. They were reconstructed from the git history of the adapters and allowlist and from ``llm_usage_logs``.
Models that had been deleted from the table, or were used before it existed, come back as ``retired`` rows: hidden
from every picker and not routed, listed only as history.

Revision ID: b4d9e2a7c1f6
Revises: a6f2c9d4e718
"""

import datetime

from alembic import op
import sqlalchemy as sa

revision = "b4d9e2a7c1f6"
down_revision = "a6f2c9d4e718"
branch_labels = None
depends_on = None

# model_id -> (added_on, retired_on) of the rows the table already has.
EXISTING = {
    "Bielik-11B-v3.0-Instruct": ("2026-03-05", "2026-12-11"),
    "gpt-4o-mini": ("2025-01-03", "2026-11-19"),
    "gemini-3.1-flash-lite": ("2026-10-29", "2026-11-19"),
    "gemini-3.5-flash-lite": ("2026-10-29", "2026-11-19"),
    "openrouter/openai/gpt-4o-mini": ("2026-10-20", None),
    "openrouter/mistralai/mistral-small-3.2-24b-instruct": ("2026-10-29", None),
    "openrouter/google/gemma-3-27b-it": ("2026-10-29", None),
    "openrouter/meta-llama/llama-3.1-8b-instruct": ("2026-10-20", None),
    "openrouter/anthropic/claude-sonnet-5.5": ("2026-11-19", None),
    "openrouter/anthropic/claude-fable-5.2": ("2026-11-19", None),
    "openrouter/google/gemma-4-31b-it": ("2026-11-27", None),
    "Bielik-11B-v3.2-Instruct": ("2026-12-11", None),
    "openrouter/mistralai/mistral-5-flash": ("2026-12-20", None),
    "openrouter/mistralai/mistral-5-nano": ("2026-12-20", None),
}

_NOT_LISTED = "Obsługiwany w kodzie przed powstaniem listy dozwolonych modeli; na listę nie trafił."

# (model_id, label, provider, added_on, retired_on, note)
HISTORY = (
    ("gpt-3.5-turbo", "GPT-3.5 Turbo (OpenAI)", "openai", "2024-06-27", "2026-10-30", _NOT_LISTED),
    ("gpt-4", "GPT-4 (OpenAI)", "openai", "2024-06-27", "2026-10-30", _NOT_LISTED),
    ("gpt-4o", "GPT-4o (OpenAI)", "openai", "2024-06-27", "2026-10-30", _NOT_LISTED),
    ("amazon.titan-tg1-large", "Titan Text Large (AWS Bedrock)", "aws-bedrock", "2024-06-27", "2026-10-30",
     _NOT_LISTED),
    ("amazon.nova-micro", "Nova Micro (AWS Bedrock)", "aws-bedrock", "2024-12-09", "2026-10-30", _NOT_LISTED),
    ("amazon.nova-pro", "Nova Pro (AWS Bedrock)", "aws-bedrock", "2024-12-15", "2026-10-30", _NOT_LISTED),
    ("Bielik-11B-v2.3-Instruct", "Bielik 11B v2.3 (CloudFerro)", "cloudferro", "2025-01-05", "2026-11-19",
     "CloudFerro przestał go udostępniać."),
    ("gemini-2.0-flash-lite-001", "Gemini 2.0 Flash Lite (Google Vertex)", "google-vertexai", "2025-11-22",
     "2026-10-29", "Wycofany przez Google; zastąpiony przez Gemini 3.5 Flash Lite."),
    ("arklabs/Bielik-11B-v3.0-Instruct", "Bielik 11B v3.0 (ARK Labs)", "arklabs", "2026-03-26", "2026-10-30",
     _NOT_LISTED),
    ("openrouter/qwen/qwen-2.5-7b-instruct", "Qwen 2.5 7B (OpenRouter)", "openrouter", "2026-10-20", "2026-11-19",
     "Żaden dostawca na OpenRouter już go nie udostępniał."),
    ("openrouter/google/gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite (OpenRouter)", "openrouter", "2026-10-21",
     "2026-11-19", "Google wycofał ten model 2026-10-20."),
)

# Notes of the already retired rows (kept when a row has its own note).
NOTES = {
    "Bielik-11B-v3.0-Instruct": "Zastąpiony przez Bielik 11B v3.2; CloudFerro wyłącza go z końcem 2026.",
    "gpt-4o-mini": "Koszty ograniczone do OpenRouter i CloudFerro; dostępny przez OpenRouter.",
    "gemini-3.1-flash-lite": "Koszty ograniczone do OpenRouter i CloudFerro.",
    "gemini-3.5-flash-lite": "Koszty ograniczone do OpenRouter i CloudFerro.",
}


def _date(value):
    return datetime.date.fromisoformat(value) if value else None


def upgrade():
    op.add_column("llm_models", sa.Column("added_on", sa.Date(), nullable=True))
    op.add_column("llm_models", sa.Column("retired_on", sa.Date(), nullable=True))
    set_dates = sa.text(
        "UPDATE llm_models SET added_on = :added_on, "
        "retired_on = CASE WHEN status = 'retired' THEN CAST(:retired_on AS DATE) END WHERE model_id = :model_id"
    )
    for model_id, (added_on, retired_on) in EXISTING.items():
        op.execute(set_dates.bindparams(model_id=model_id, added_on=_date(added_on), retired_on=_date(retired_on)))
    # Rows added by hand through POST /llm_models.
    op.execute("UPDATE llm_models SET added_on = CAST(created_at AS DATE) WHERE added_on IS NULL")
    op.alter_column("llm_models", "added_on", server_default=sa.text("CURRENT_DATE"))
    set_note = sa.text(
        "UPDATE llm_models SET note = :note WHERE model_id = :model_id AND status = 'retired' AND note IS NULL"
    )
    for model_id, note in NOTES.items():
        op.execute(set_note.bindparams(model_id=model_id, note=note))
    insert = sa.text(
        "INSERT INTO llm_models (model_id, label, provider, external, verified, status, added_on, retired_on, note) "
        "VALUES (:model_id, :label, :provider, :external, false, 'retired', :added_on, :retired_on, :note) "
        "ON CONFLICT (model_id) DO NOTHING"
    )
    for model_id, label, provider, added_on, retired_on, note in HISTORY:
        op.execute(insert.bindparams(model_id=model_id, label=label, provider=provider,
                                     external=provider == "openrouter", added_on=_date(added_on),
                                     retired_on=_date(retired_on), note=note))


def downgrade():
    models = sa.table("llm_models", sa.column("model_id", sa.String), sa.column("status", sa.String))
    op.execute(models.delete().where(models.c.model_id.in_([row[0] for row in HISTORY]),
                                     models.c.status == "retired"))
    op.drop_column("llm_models", "retired_on")
    op.drop_column("llm_models", "added_on")
