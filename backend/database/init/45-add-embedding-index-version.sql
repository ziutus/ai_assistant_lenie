-- Bootstrap counterpart to Alembic revision e2b7c49a1d63.
\c "lenie-ai";

ALTER TABLE IF EXISTS document_embeddings ADD COLUMN IF NOT EXISTS index_version smallint NOT NULL DEFAULT 1;
