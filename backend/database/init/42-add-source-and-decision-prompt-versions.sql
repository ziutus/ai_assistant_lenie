-- Bootstrap counterpart to Alembic revision c6a9f205d7e4.
\c "lenie-ai";

ALTER TABLE IF EXISTS external_service_events ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS document_information_sources ADD COLUMN IF NOT EXISTS attribution_prompt_version varchar(64);
ALTER TABLE IF EXISTS document_source_relationships ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS entity_relation_evidence ADD COLUMN IF NOT EXISTS verification_prompt_version varchar(64);
ALTER TABLE IF EXISTS entity_relation_evidence ADD COLUMN IF NOT EXISTS verified boolean;
