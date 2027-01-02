"""Store embeddings as halfvec (fp16) and drop the unused HNSW indexes.

halfvec halves the vector storage and keeps the same search results (measured
on the NAS: identical top 20 for 200 queries). The idx_emb_* indexes were built
over an ``embedding::vector(N)`` expression that the similarity query never
used.

Revision ID: c5d9e2f4a817
Revises: f8a31c6d2e90
"""

from alembic import op

revision = "c5d9e2f4a817"
down_revision = "f8a31c6d2e90"
branch_labels = None
depends_on = None

_HNSW_INDEXES = (
    ("idx_emb_ada002", 1536, "text-embedding-ada-002"),
    ("idx_emb_titan_v1", 1536, "amazon.titan-embed-text-v1"),
    ("idx_emb_titan_v2", 1024, "amazon.titan-embed-text-v2:0"),
    ("idx_emb_stella_en", 1024, "dunzhang/stella_en_1.5B_v5"),
    ("idx_emb_bge_m3", 1024, "BAAI/bge-m3"),
)


def _set_column_type(type_name: str) -> None:
    # A database created from database/init already has the target type.
    op.execute(f"""
        DO $$
        BEGIN
            IF (SELECT udt_name FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = 'document_embeddings'
                  AND column_name = 'embedding') <> '{type_name}' THEN
                ALTER TABLE document_embeddings
                    ALTER COLUMN embedding TYPE {type_name} USING embedding::{type_name};
            END IF;
        END $$
    """)


def upgrade() -> None:
    # The rewrite needs an exclusive lock; fail instead of queueing behind a long transaction.
    op.execute("SET LOCAL lock_timeout = '30s'")
    for name, _, _ in _HNSW_INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
    _set_column_type("halfvec")


def downgrade() -> None:
    # The fp16 rounding is not undone: values keep halfvec precision.
    op.execute("SET LOCAL lock_timeout = '30s'")
    _set_column_type("vector")
    for name, dimensions, model in _HNSW_INDEXES:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {name} ON document_embeddings "
            f"USING hnsw ((embedding::vector({dimensions})) vector_cosine_ops) WHERE model = '{model}'"
        )
