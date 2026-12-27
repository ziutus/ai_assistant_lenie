"""Search traces: one record per search execution, kept 30 days.

Revision ID: e7b3a9c41f25
Revises: c5d9e2f4a817
"""

from alembic import op

revision = "e7b3a9c41f25"
down_revision = "c5d9e2f4a817"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE search_traces (
            id SERIAL PRIMARY KEY,
            interpretation_log_id INTEGER REFERENCES search_interpretation_logs(id) ON DELETE SET NULL,
            trace JSONB NOT NULL,
            comment TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMP NOT NULL DEFAULT NOW() + INTERVAL '30 days'
        )
        """
    )
    op.execute("CREATE INDEX idx_search_traces_expires ON search_traces(expires_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS search_traces")
