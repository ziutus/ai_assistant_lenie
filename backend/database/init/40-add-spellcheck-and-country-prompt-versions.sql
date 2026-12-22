-- These tables are managed by Alembic. Also cover bootstrap schemas which
-- already contain them. Revision f61dc2073a8b fills in fresh Alembic installs.
\c "lenie-ai";

ALTER TABLE IF EXISTS transcript_spellcheck_memory ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS transcript_correction_applications ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS country_detection_runs ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
ALTER TABLE IF EXISTS country_tag_decisions ADD COLUMN IF NOT EXISTS prompt_version varchar(64);
