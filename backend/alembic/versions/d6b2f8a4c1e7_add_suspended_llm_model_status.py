"""Temporary ``suspended`` status for llm_models, with a reason and the date it was suspended.

Revision ID: d6b2f8a4c1e7
Revises: c5a9e1f3b7d2
"""

from alembic import op

revision = "d6b2f8a4c1e7"
down_revision = "c5a9e1f3b7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE llm_models ADD COLUMN IF NOT EXISTS suspended_reason TEXT")
    op.execute("ALTER TABLE llm_models ADD COLUMN IF NOT EXISTS suspended_at DATE")
    op.execute("ALTER TABLE llm_models DROP CONSTRAINT IF EXISTS ck_llm_models_status")
    op.execute("ALTER TABLE llm_models ADD CONSTRAINT ck_llm_models_status "
               "CHECK (status IN ('active', 'deprecated', 'retired', 'suspended'))")


def downgrade() -> None:
    op.execute("UPDATE llm_models SET status = 'retired', retired_on = COALESCE(suspended_at, CURRENT_DATE) "
               "WHERE status = 'suspended'")
    op.execute("ALTER TABLE llm_models DROP CONSTRAINT IF EXISTS ck_llm_models_status")
    op.execute("ALTER TABLE llm_models ADD CONSTRAINT ck_llm_models_status "
               "CHECK (status IN ('active', 'deprecated', 'retired'))")
    op.execute("ALTER TABLE llm_models DROP COLUMN IF EXISTS suspended_at")
    op.execute("ALTER TABLE llm_models DROP COLUMN IF EXISTS suspended_reason")
