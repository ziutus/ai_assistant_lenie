-- Bootstrap counterpart to Alembic revision bf20a6c379d1.
\c "lenie-ai";

ALTER TABLE IF EXISTS document_entities ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS persons ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS organizations ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS place_profiles ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS geo_events ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS tool_recommendations ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS tool_candidates ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS tool_recommendation_evidence ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
