-- Bootstrap counterpart to Alembic revision 35be9240c8f1.
\c "lenie-ai";

ALTER TABLE IF EXISTS document_entities ADD COLUMN IF NOT EXISTS prompt_evidence jsonb;
ALTER TABLE IF EXISTS document_persons ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS ner_context_classifications ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS ner_context_classifications ADD COLUMN IF NOT EXISTS confirmation_prompt_version varchar(64);
