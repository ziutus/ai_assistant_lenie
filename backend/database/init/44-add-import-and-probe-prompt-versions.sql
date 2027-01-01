-- Bootstrap counterpart to Alembic revision d3914f78ab25.
\c "lenie-ai";

ALTER TABLE IF EXISTS addresses ADD COLUMN IF NOT EXISTS review_prompt_versions jsonb;
ALTER TABLE IF EXISTS documents ADD COLUMN IF NOT EXISTS footnote_marker_decisions jsonb;
ALTER TABLE IF EXISTS llm_usage_logs ADD COLUMN IF NOT EXISTS prompt_dependencies jsonb;
ALTER TABLE IF EXISTS contact_photos ADD COLUMN IF NOT EXISTS classification_prompt_version varchar(64);
ALTER TABLE IF EXISTS document_images ADD COLUMN IF NOT EXISTS recipe_match_prompt_version varchar(64);
