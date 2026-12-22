"""Record the prompt version of PR analyses and LLM calls.

Revision ID: c6f3a8e1d902
Revises: b7e4c2a9f615
"""

import sqlalchemy as sa
from alembic import op

revision = "c6f3a8e1d902"
down_revision = "b7e4c2a9f615"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing analyses used the wording preserved by the built-in template.
    op.add_column(
        "document_pr_analyses",
        sa.Column("prompt_version", sa.String(64), nullable=False, server_default="pr_analysis-builtin"),
    )
    op.alter_column("document_pr_analyses", "prompt_version", server_default=None)
    op.add_column("llm_usage_logs", sa.Column("prompt_version", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_usage_logs", "prompt_version")
    op.drop_column("document_pr_analyses", "prompt_version")
