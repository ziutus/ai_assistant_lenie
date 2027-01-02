# Backend Database — CLAUDE.md

PostgreSQL database schema for Project Lenie. Init scripts are executed automatically by the `postgres` Docker image on first container startup (when the data volume is empty).

## How Init Scripts Are Used

Revision `bf20a6c379d1` adds nullable review prompt provenance for entity descriptions, world events and tool recommendations, and prompt labels for tool candidates and evidence. The bootstrap counterpart is `init/43-add-review-and-catalog-prompt-versions.sql`.


The scripts in `init/` are copied into `/docker-entrypoint-initdb.d` inside the PostgreSQL container (see `infra/docker/Postgresql/Dockerfile`). PostgreSQL's official Docker image executes all `.sql` files in that directory **once** — only when the data directory is empty (first run). Re-running the container with an existing volume will **not** re-execute the scripts.

To re-initialize the database, delete the named volume (`lenie-ai-db-data-3`) and restart the container.

Revision \`d3914f78ab25\` adds nullable address review provenance, accepted contact photo classifications,
recipe image labels, footnote marker decisions, and composed prompt dependencies in usage logs.
The bootstrap counterpart is \`init/44-add-import-and-probe-prompt-versions.sql\`.

## Database: `lenie-ai`

PostgreSQL 18 with the **pgvector** extension for vector similarity search.

Revision `f61dc2073a8b` adds nullable prompt labels to the country detection audit, its per-country
decisions, transcript spellcheck memory and transcript correction applications. It also initializes
the database-local signing key for spellcheck proposal provenance. Document and analysis-run results
reuse the existing JSON prompt-version columns.

Revision `35be9240c8f1` adds nullable prompt labels to document person links and NER context verdicts.
Person verdicts also retain the second-pass version when a confirmation verdict was returned.
`document_entities.prompt_evidence` stores model provenance for counted mentions and contextual
entity decisions. Scoped quotes carry their own labels in the existing `scoped_mentions` JSON.

### Table: `public.organization_relations`

Company-only KRS shareholder evidence with dates, source and check time; nullable person FK is reserved. Migration `d91f7a6b203e` (parent `c82e6f904ab1`) uses dated/undated unique indexes per organization/role/source/subject, manual subject links with rejection, owner CASCADE and subject SET NULL.

### Table: `public.organization_identifiers`

Human-entered registry numbers: `id`, indexed `organization_id` (FK → `organizations.id`, ON DELETE CASCADE), `country_code` varchar(2), `identifier_type` varchar(30), `value` text, optional `source_url`/`note`, `created_at`. Unique `(country_code, identifier_type, value)`; multiple numbers per organization are allowed, merges transfer them, splits retain them on the original and automatic orphan deletion preserves their owner (migration `c82e6f904ab1`, parent `a7d3c5e9b214`).

### Table: `public.documents`

Main document storage. Each row represents a collected web resource (article, video, transcript, etc.).

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `url` | `text NOT NULL` | Source URL |
| `document_type` | `varchar(50) NOT NULL` | One of: movie, youtube, link, webpage, text_message, text, email, social_media_post, obsidian_note (read-only rows created by `library/obsidian_reimport_service.py`, Epic 42) — full list in `document_types` lookup table |
| `processing_status` | `varchar(50) NOT NULL` | Processing state (default: `URL_ADDED`) |
| `processing_error_code` | `text` | Error details when `processing_status = ERROR` |
| `title` | `text` | Original title |
| `title_english` | `text` | English translation of title |
| `text` | `text` | Cleaned text content |
| `text_raw` | `text` | Raw capture before cleanup (transcripts with timestamps, e-mail bodies). Webpage HTML is in object storage as `{uuid}.html` (`library/raw_html.py`); only older rows still hold it here, and `/website_get` returns it as `text_raw` either way |
| `text_english` | `text` | English translation of text |
| `text_md` | `text` | Markdown version of text |
| `text_extracted` | `text` | Raw LLM article extraction output (pre `clean_article_text()`), diagnostic only — not exposed via API |
| `summary` | `text` | AI-generated summary |
| `summary_english` | `text` | English translation of summary |
| `language` | `varchar(10)` | Detected language code |
| `tags` | `text` | Comma-separated tags |
| `discovery_source_id` | `integer` | Discovery source (how the user found the document) — FK → `discovery_sources.id` (stage 11d; wire format keeps the NAME under `source`); unknown names are auto-created by `Document.set_discovery_source()` |
| `byline` | `text` | Document author(s) display cache (comma-separated); structured links in `document_persons` (role=`author`) |
| `search_terms` | `text` | Retrieval phrases generated on request or during document analysis and editable by the reader. |
| `search_terms_prompt_version` | `varchar(64)` | Label of the prompt that produced the current terms (revision `e7a52f0b3d19`). Nullable for legacy and manually edited values. |
| `chunk_prompt_versions` | `jsonb` | Transcript chunk labels feeding the current search terms and each tag added from the chunk analysis. Cleared for replaced search terms and removed tags (revision `7b9d1c4f6a82`). |
| `byline_method` | `varchar(10)` | How `byline` was set: `manual`, `llm` or `html`; `NULL` for legacy/import-set values. CHECK constraint `ck_documents_byline_method` |
| `note` | `text` | User notes |
| `paywall` | `boolean` | Whether content is behind a paywall (default: false) |
| `published_on` | `date` | Publication date |
| `published_on_method` | `varchar(10)` | How `published_on` was set: `manual` (reviewer typed it on `/chunks`) or `llm` (`extract_publication_date`); `NULL` for legacy/import-set values. CHECK constraint `ck_documents_published_on_method` |
| `ingested_at` | `timestamp` | When the document entered Lenie (stage 11g rename from created_at; other tables keep their own created_at) |
| `document_length` | `integer` | Text length in characters |
| `chapter_list` | `text` | Chapter/section list (for videos/transcripts) |
| `chapter_types` | `jsonb` (nullable) | Ordered H2 types (TEMAT, REKLAMA, SZUM, ZRODLA); NULL or count mismatch resolves to all TEMAT. |
| `analysis_progress_marks` | `jsonb NULL` | Stages of the text analysis marked as done by hand (`{stage: ISO time}`), migration `d7a3e5b19f84`. |
| `outline_md` | `text NULL` | Approved topical Markdown outline, separate from timestamped chapters |
| `outline_anchors` | `jsonb NULL` | Version 1 payload: `outline_sha256` (UTF-8 SHA-256 of the exact outline) and `anchors` (`title`, verbatim `sentence`), at most 40 |
| `original_id` | `text` | External identifier (e.g. YouTube video ID) |
| `transcript_job_id` | `text` | Transcription service job ID |
| `ai_summary_needed` | `boolean` | Flag: needs AI summary (default: false) |
| `uuid` | `varchar(100) NOT NULL DEFAULT gen_random_uuid()` | Global document identifier (ADR-015), UNIQUE |
| `collection_id` | `integer` | FK → `collections.id` (`ON DELETE SET NULL`) — thematic collection (ADR-017: 1:N; replaced the never-used `project` string column in stage 11c) |
| `obsidian_note_paths` | `jsonb NOT NULL DEFAULT '[]'` | Vault-relative paths of notes written *from* this document (populated by the `/lenie-obsidian-note` skill) — not to be confused with `obsidian_source_hash` below, which is about notes imported *into* this row |
| `obsidian_source_hash` | `varchar(64)` | SHA-256 of the source `.md` file's raw content, set only on `document_type='obsidian_note'` rows — change-detection key for `library/obsidian_reimport_service.py` (Epic 42) re-syncing an existing vault note |

**Indexes:** `document_type`, `processing_status`, `ingested_at`, `url`, `collection_id`, `discovery_source_id`, `published_on`, `paywall`, `ai_summary_needed`, `publisher_id`.

Migration `c83f0e2a619d` (after `a84d921cf607`) adds nullable `outline_anchors`.
The session-model skill produces anchors; the backend only validates, stores and
locates them. `/website_save` accepts JSON in the `outline_anchors` form field;
an empty field or JSON `null` clears it, omission preserves it. `/website_get`
returns the JSON object. Sentences must be non-empty and at most 600 characters.
On YouTube transcripts without `chapter_list`, analysis uses matching-hash anchors
after filler removal, unless speaker labeling was applied. Stale/invalid anchors,
fewer than two located topics or a split error fall back to size-based chunks.
Editing `outline_md` invalidates anchors by hash; it does not change `chapter_list`.

### Table: `public.document_embeddings`

Vector embeddings for document chunks used in similarity search.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `language` | `varchar(10)` | Language of the embedded text |
| `text` | `text` | Translated/processed text that was embedded |
| `text_original` | `text` | Original text before translation |
| `embedding` | `halfvec` | Vector embedding, 16-bit floats (dimensionless — supports multiple models with different dimensions) |
| `model` | `varchar(100) NOT NULL` | Embedding model used |
| `chunk_id` | `integer` | FK → `document_chunks.id` (`ON DELETE SET NULL`), NULL for embeddings generated directly from the document (fallback path when no reviewed chunk run exists) |
| `created_at` | `timestamp` | Row creation timestamp |
| `index_version` | `smallint NOT NULL DEFAULT 1` | Which splitter produced the row (`library/embedding_chunking.py`). Search, counts and "missing embeddings" read only the version of `EMBEDDING_INDEX_VERSION`; bootstrap `init/45-add-embedding-index-version.sql`, Alembic `e2b7c49a1d63` |

**Indexes:** `document_id`, `model`, `chunk_id`. No vector index: similarity search is an exact scan (ADR-020).

### Table: `public.document_analysis_runs`

One row per chunk-analysis pass over a document (`library/document_analysis_service.py`, `POST /document/<id>/analyze_chunks`). A document can have several runs — e.g. a book typically has one `split_only` run over the whole text plus one `article` run per chapter.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `model` | `varchar(100) NOT NULL` | LLM model used for the analysis |
| `chunk_size` | `integer NOT NULL DEFAULT 5000` | Target chunk size in characters |
| `synthesis` | `text` | LLM-generated overview of the whole run (shown as a collapsible "Synteza" panel in `/chunks/:id`) |
| `prompt_versions` | `jsonb` | Under `synthesis`, the distinct transcript prompt labels of the inputs used to generate the overview. |
| `speakers` | `jsonb NOT NULL DEFAULT '[]'` | Detected speaker list, `mode=transcript` only |
| `mode` | `varchar(20) NOT NULL DEFAULT 'transcript'` | `transcript` (YouTube/movie STT — LLM rewrite + speaker labeling, split by sentence) or `article` (webpage/link/text/book chapters — no rewrite, source markdown already clean so every chunk's `corrected_text` is `NULL` by design; split by markdown headings) |
| `status` | `varchar(20) NOT NULL DEFAULT 'created'` | Run review workflow: `created` → `in_review` → `reviewed`; `superseded` = abandoned run replaced by a newer run of the same `document_id`+`scope` (set by `document_analysis_service.supersede_unfinished_runs`) |
| `scope` | `varchar(200)` | Human-readable analysed range (e.g. a book chapter title); `NULL` = whole document |
| `created_at` | `timestamp` | Row creation timestamp |

### Table: `public.document_chunks`

One row per chunk produced by a run.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `run_id` | `integer NOT NULL` | FK → `document_analysis_runs.id` (CASCADE delete) |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `position` | `smallint NOT NULL` | 1-based order within the run |
| `type` | `varchar(20) NOT NULL` | `TEMAT` (on-topic) / `REKLAMA` (sponsored) / `SZUM` (extraction junk — portal nav, cookie banners; auto-approved, excluded from note-writing) |
| `topic` | `varchar(500)` | Short topic label |
| `original_text` | `text NOT NULL` | Source text of the chunk |
| `corrected_text` | `text` | LLM-rewritten text — populated only for `mode=transcript`; always `NULL` for `mode=article` (no rewrite step, not a data quality issue) |
| `summary` | `text` | 2-3 sentence LLM summary |
| `seg_start` / `seg_end` | `integer` | Segment index range within the transcript (`mode=transcript` only) |
| `rewrite_ratio` | `smallint` | STT rewrite change ratio (`mode=transcript` only) |
| `prompt_versions` | `jsonb` | Producer label by output field (`type`, `topic`, `corrected_text`, `summary`, `rewrite_ratio`). Manual changes clear the affected entries. |
| `status` | `varchar(30) NOT NULL DEFAULT 'pending'` | `pending` / `approved` / `needs_reanalysis` / `split_requested` / `split` / `skipped` |
| `split_at_seg` | `integer` | Segment offset for a pending manual split |
| `split_first_type` / `split_second_type` | `varchar(20)` | Resulting types after executing a split |
| `created_at` / `updated_at` | `timestamp` | Row timestamps |
| `obsidian_note_paths` | `text[] NOT NULL DEFAULT '{}'` | Vault-relative paths of notes written from this chunk (populated by the `/lenie-obsidian-note` skill) |
| `obsidian_note_not_needed` | `boolean NOT NULL DEFAULT false` | Reviewer flag: this TEMAT chunk is not worth a standalone Obsidian note. Excluded from the "chunks missing an Obsidian note" counter/filter; still embedded when `approved`. Migration `a7c3e1f9d2b4`. |

### Table: `public.document_topic_sections`

LLM-synthesized grouping of a run's chunks by topic — drives the book/chapter drill-down accordion in `/chunks/:id` (used once a run exceeds the UI's `SECTION_VIEW_THRESHOLD`). Coverage of a run's chunks is partial by design — LLM synthesis doesn't always assign every chunk to a section.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `run_id` | `integer NOT NULL` | FK → `document_analysis_runs.id` (CASCADE delete) |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `position` | `smallint NOT NULL` | Order within the run |
| `type` | `varchar(20) NOT NULL` | `TEMAT` / `REKLAMA` / `SZUM` |
| `title` | `varchar(500)` | Section title (editable via `PATCH /topic_section/<id>`) |
| `summary` | `text` | LLM summary of the section |
| `prompt_versions` | `jsonb` | Distinct transcript prompt labels used for each section field (`type`, `title`, `chunk_positions`, `summary`). |
| `chunk_positions` | `integer[] NOT NULL` | Positions of the `document_chunks` rows belonging to this section |
| `created_at` / `updated_at` | `timestamp` | Row timestamps |

### Table: `public.document_removed_lines`

Training data for `article_cleaner.py`: lines a human manually removed from a chunk or document during review. Survives run/chunk deletion (`run_id`/`chunk_id` are `SET NULL`, not `CASCADE`) so aggregate queries (e.g. most-removed lines per portal, joined on `documents.url`) keep working after runs are re-created.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `run_id` | `integer` | FK → `document_analysis_runs.id` (`SET NULL` on delete) |
| `chunk_id` | `integer` | FK → `document_chunks.id` (`SET NULL` on delete) |
| `source` | `varchar(20) NOT NULL` | `manual` (removed in chunk-review UI) or `szum_chunk` (whole SZUM/REKLAMA chunk dropped by "Wyczyść dokument") |
| `line_text` | `text NOT NULL` | The removed line/block |
| `created_at` | `timestamp` | Row creation timestamp |

### Table: `public.document_entities`

Raw NER entities (person/place mentions) per document — MVP of [`docs/ner-integration-plan.md`](../../docs/ner-integration-plan.md). Populated by `library/entity_service.py` from the NER microservice (`ner_service/`, via `library/ner_client.py`). Rows are derived data: a refresh **replaces** the document's rows (unlike `tags`, which accumulates). Deliberately no disambiguation columns — persons get dedicated tables in a later stage ([ADR-037](../../docs/adr/adr-037-person-registry-dedicated-tables.md)), places get verification + tags ([ADR-018](../../docs/adr/adr-018-geo-place-ner-locationiq.md)).

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `entity_type` | `varchar(20) NOT NULL` | `persName` / `geogName` / `placeName` (spaCy `pl_core_news_lg` labels) |
| `entity_text` | `text NOT NULL` | Base form of the mention (lemma when available — inflected variants aggregate into one row) |
| `mention_count` | `integer NOT NULL DEFAULT 1` | Number of mentions aggregated into this row |
| `variants` | `text[] NOT NULL DEFAULT '{}'` | Distinct surface forms as seen in the text ("Kijów", "Kijowa") — matched by the chapter-scoped entity filter (`entity_service.filter_entities_to_text`) regardless of inflection; empty = row predates the column (refilled on next refresh) |
| `geocode_id` | `integer` | FK → `geocode_cache.id` (`SET NULL` on delete) — stage-3 geocoder verdict for place entities; `NULL` = not checked yet |
| `place_verification_status` | `varchar(20) NULL` | `needs_review`, `confirmed`, `rejected`; NULL retains the ordinary verification path |
| `place_review_reason` | `varchar(100) NULL` | Generic-name rule ID or missing confirmed geocode reason |
| `created_at` | `timestamp` | Row creation timestamp |

**Constraints/indexes:** UNIQUE `(document_id, entity_type, entity_text)`; indexes on `document_id`, `entity_type` and `geocode_id`.

### Table: `public.document_references`

Footnotes/references extracted out of a book's `text_md` (`library/references.py`, CLI: `imports/extract_references.py`). OCR-ed books carry footnote lines inline where they fell on the scanned page — they interrupt reading and pollute NER/embeddings (footnote URLs used to become person entities). Replace semantics per document; the reader renders a per-chapter "Przypisy" section from these rows (`GET /document/<id>/chapter/<pos>` → `references`).

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | 1-based, matches `detect_chapters()`; `NULL` = unassigned |
| `marker` | `varchar(10) NOT NULL` | Footnote number as printed ("18" — superscript markers normalized to digits) |
| `ref_text` | `text NOT NULL` | Full footnote text |
| `url` | `text` | First URL found in the footnote, normalized to `https://` |
| `created_at` | `timestamp` | Row creation timestamp |

### Table: `public.document_events`

Timeline events discussed in a document, extracted chapter by chapter by `library/timeline_events.py` and managed
with replace semantics by `imports/extract_events.py`. LLM output is accepted only when its anchor quote occurs in the
source fragment; Polish exact and coarse dates are normalized for chronological sorting.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | 1-based position from `detect_chapters()`; `NULL` for chapterless documents |
| `event_date` | `date` | Exact date or beginning of a normalized range |
| `event_date_end` | `date` | End of a normalized month/year/decade/century range |
| `date_precision` | `varchar(10) NOT NULL` | `day`, `month`, `year`, `decade`, `century`, `era`, or `unknown` |
| `date_text` | `text NOT NULL` | Original date expression returned from the source text |
| `sort_year` | `integer` | Sort key, including approximate years for coarse expressions |
| `description` | `text NOT NULL` | One-sentence factual event description |
| `anchor_quote` | `text` | Short exact quote grounding the event in the source fragment |
| `prompt_version` | `varchar(64)` | Label of the standalone extractor prompt. Nullable for legacy, combined and manually corrected values. |
| `created_at` | `timestamp` | Row creation timestamp |

**Index:** `(document_id, sort_year)`.

### Table: `public.document_time_periods`

Historical periods a document's content is about (e.g. "starożytny Egipt", "zimna wojna", "współczesność"),
classified by `library/time_periods.py` — per reader chapter for books, one whole-document row set for chapterless
documents — and managed with replace semantics by `imports/extract_time_periods.py`. Year ranges enable future
search filtering by period ("texts about the 1980s" = range overlap); BCE years are stored as negative integers.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | 1-based position from `detect_chapters()`; `NULL` for chapterless documents |
| `position` | `integer NOT NULL` | Order within the chapter, `0` = main period |
| `subject_period_label` | `varchar(100) NOT NULL` | Short Polish period name returned by the LLM |
| `subject_period_start_year` | `integer` | Approximate first year; negative = BCE |
| `subject_period_end_year` | `integer` | Approximate last year; negative = BCE |
| `confidence` | `varchar(10) NOT NULL` | `high`, `medium`, or `low` |
| `evidence` | `text` | One LLM sentence: what in the text grounds the classification |
| `prompt_version` | `varchar(64)` | Label of the standalone classifier prompt. Nullable for legacy and combined results. |
| `created_at` | `timestamp` | Row creation timestamp |

Revision `a6e31b7d4c92` adds these columns and the nullable `document_information_sources.prompt_version`
for publication links produced by standalone timeline extraction. The init SQL also declares the columns
on the tables it creates. Alembic creates and updates `document_time_periods`.

**Indexes:** `(document_id, chapter_position)`, `(period_start_year, period_end_year)`.

### Table: `public.document_tones`

Emotional tone and language register of a chapter, classified by `library/tones.py` — per reader chapter for
books, one whole-document row for chapterless documents — and managed with replace semantics by
`imports/extract_tones.py`. Emotion ("radosny") and register ("dziecinny") are deliberately separate axes:
mixing them into one label made the LLM drop the register. All labels come from closed Polish lists validated
in Python (LLM output with stripped diacritics is canonicalized, e.g. "srednia" → "średnia"); one row per chapter.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | 1-based position from `detect_chapters()`; `NULL` for chapterless documents |
| `emotion` | `varchar(20) NOT NULL` | Main emotion: `neutralny`, `radosny`, `smutny`, `gniewny`, `alarmistyczny`, `podniosły`, `refleksyjny` |
| `secondary_emotions` | `varchar(100)` | Up to 2 extra emotions from the same list, comma-separated |
| `sentiment` | `varchar(10) NOT NULL` | `pozytywne`, `negatywne`, `neutralne`, or `mieszane` |
| `intensity` | `varchar(10) NOT NULL` | `niska`, `średnia`, or `wysoka` |
| `registers` | `varchar(100)` | Up to 2 language registers (`formalny`, `potoczny`, `dziecinny`, `wulgarny`, `obraźliwy`, `ironiczny`), comma-separated |
| `evidence` | `text` | One LLM sentence grounding the classification |
| `core_tone` | `jsonb` | The chapter's tone recomputed without its outlier passages: the six tone fields plus `excluded` (passages cut out), `model` and `prompt_version`. NULL until requested. Replacing the tone also replaces this value. |
| `prompt_version` | `varchar(64)` | Label of the standalone tone classifier prompt. Nullable for older, combined or manually corrected results. |
| `created_at` | `timestamp` | Row creation timestamp |

**Index:** `(document_id, chapter_position)`.

### Table: `public.document_tone_spans`

Passages of a document found ON REQUEST by `library/tone_spans.py` (migration `7d2e9b4f1a63`): `role='outlier'` — the
tone clearly differs from the rest of the chapter (a malicious remark, irony; `label` from a closed list: złośliwy,
obraźliwy, ironiczny, wulgarny, agresywny, pogardliwy, manipulacyjny) — or `role='key'` — the sentence that states the
substance whatever its tone, which may sit inside an outlier. `quote` is verbatim text of the document (a quote the
model invented is dropped before storing). A reviewer settles each row (`status` `proposed` → `confirmed` /
`rejected`); a re-detection replaces only `proposed` rows of its scope and never re-adds a settled quote.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | Like `document_tones`; `NULL` for chapterless documents |
| `role` | `varchar(10) NOT NULL` | `outlier` or `key` |
| `label` | `varchar(30) NOT NULL` | Closed-list label for an outlier, `kluczowy` for a key passage |
| `quote` | `text NOT NULL` | Verbatim passage; the reader finds it by exact match |
| `note` | `text` | One model sentence of reasoning |
| `importance` | `smallint` | 1–3, key passages only |
| `status` | `varchar(10) NOT NULL` | `proposed` (default), `confirmed`, `rejected` |
| `model` | `varchar(120)` | Model that proposed it |
| `prompt_version` | `varchar(64)` | Label of the passage detection prompt. Nullable for older or manually corrected results. Review status changes preserve it. |
| `created_at` | `timestamp` | Row creation timestamp |

Alembic creates both tone tables and adds their nullable prompt version columns in revision `e14c8b7d2a65`.

**Index:** `(document_id, chapter_position)`.

### Table: `public.control_questions`

Lookup/reference table of geopolitical "control questions" (analytical prompts like "Jaką ma armię w porównaniu
do innych?"), imported from the Obsidian vault's `_pytania_kontrolne/` question bank by
`imports/import_control_questions.py` — replace semantics per `source_file` (safe to re-run after editing
questions in Obsidian). The backend (NAS) does have runtime read access to the vault for `library/obsidian_reimport_service.py` (Epic 42), but only under the folders listed in `OBSIDIAN_SYNC_SUBFOLDERS` — `_pytania_kontrolne/` is outside that scope, so this table remains the only copy of the question bank available to `library/control_question_selection.py`'s router at runtime.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `source_file` | `varchar(255) NOT NULL` | Originating `.md` filename in `_pytania_kontrolne/` |
| `section_header` | `text NOT NULL` | The question itself (the `##`/`#` heading, hash markers stripped) |
| `body` | `text` | Explanatory context/examples from under the heading; not yet used by the router |
| `tags` | `varchar(255)` | Comma-separated thematic tags this question applies to (same convention as `documents.tags`) |
| `position` | `integer NOT NULL` | Order within `source_file` |
| `active` | `boolean NOT NULL` | Soft-disable a question without deleting history that references it |
| `created_at` / `updated_at` | `timestamp` | Row timestamps |

**Index:** `(source_file)`.

### Table: `public.document_control_answers`

Control questions a document actually answers, selected per reader chapter by the cheap-LLM (Bielik) router in
`library/control_question_selection.py` — zero LLM calls when the document has no tag matching any active
question. Managed with replace semantics by `refresh_document_control_answers()`; wired into
`library/document_enrichment.py`'s automatic per-document enrichment stage. `question_header`/`tags` are a
snapshot taken at selection time (not just the `question_id` FK) so a later re-import of the question bank never
silently invalidates historical answers.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chapter_position` | `integer` | 1-based position from `detect_chapters()`; `NULL` for chapterless documents |
| `question_id` | `integer` | FK to `control_questions.id` (`SET NULL` on delete) |
| `question_header` | `text NOT NULL` | Snapshot of the question text at selection time |
| `tags` | `varchar(255)` | Snapshot of the question's tags at selection time |
| `answer_summary` | `text NOT NULL` | 1-2 sentence answer the router extracted from the fragment |
| `evidence` | `text` | Optional short quote/pointer grounding the answer |
| `prompt_version` | `varchar(64)` | Router prompt label. NULL for historical or manually authored answers |
| `created_at` | `timestamp` | Row creation timestamp |

The control-question tables are created by Alembic, with the prompt version added by
`4c6a9f2d8b71`. The control-question bank import manages question rows. The selector
replaces answer rows. If manual editing is added, changes to generated answer fields
must clear the label.

**Index:** `(document_id, chapter_position)`.

### Table: `public.recipe_ingredients`

Products of recipe ingredient lines, one row each (`library/recipe_ingredients.py`), derived from `documents.text_md`
and rebuildable. Key `(document_id, line_no, item_no)`; `name`, `quantity`/`quantity_max`, `unit`, `grams`, `category`
(shop department), `variant` (`main`/`alternative`/`wege`), `optional`, `needs_review` + `review_reason`,
`prompt_version`, `model`. Rows whose `source_hash` no longer matches the recipe's ingredient lines are ignored.

### Table: `public.recipe_ratings`

One household member's opinion on a recipe: `document_id` + `user_id` (unique, both cascade), `liked`
(true / false / NULL), `comment`, `updated_at`. A row with neither is deleted. Written by
`PUT /recipes/<id>/rating` (`library/recipe_routes.py`).

### Tables: `public.meal_plan_entries`, `public.shopping_items`, `public.ingredient_aliases`

Weekly meal plan (a row = a meal switched on for a date, optional recipe, portions, wege), what was ticked or added on
a week's shopping list, and product names the reader merged.

### Table: `public.document_images`

Images belonging to a document, from one of two independent sources — distinguished by which of `url`/`storage_key` is set (`document_images_source_present` CHECK: exactly one required):

- **url-sourced** — extracted out of a document's article text (`library/article_cleaner.py`). `clean_article_text()` replaces inline `![alt](url)` markdown images with `[imgN]` markers in `text_md` — the URL used to be discarded on cleanup. This table preserves it (plus the adjacent caption/credit line, when present — attached via `article_quality.photo_caption_candidates()`, the same classification used to score photo sourcing) so `article_quality.py` can score it without the image markup needing to stay inline in the text shown to readers/LLM.
- **storage_key-sourced** — illustrations extracted from an imported book PDF (`library/book_pdf_import.py:extract_page_images()`), stored via `library/storage.py`'s `ObjectStorage` under `documents/<uuid>/images/<n>.<ext>`.

Replace-per-document semantics (like `document_entities`), but the two sources are replaced independently by `library/document_images.py`'s `replace_document_images()` (url-sourced only, `storage_key IS NULL`; called from `imports/dynamodb_sync.py` and `library/chunk_review_routes.py`'s `reclean_preview`) and `replace_storage_images()` (storage_key-sourced only, `storage_key IS NOT NULL`; called from `book_pdf_import.py:import_pdf_book()` and the `imports/book_extract_images.py` backfill) — each filters its `DELETE` so re-cleaning a web article can never drop a book's PDF images, or vice versa.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK to `documents.id` (CASCADE delete) |
| `chunk_id` | `integer` | FK to `document_chunks.id` (`SET NULL` on delete) — always `NULL` for now, set aside for a future per-chunk association |
| `position` | `smallint` | 0-based position of the `[imgN]` marker in the cleaned text (url-sourced); for storage_key-sourced rows, index used to build the storage key — `NULL` for backfilled images with no marker in the existing `text_md` |
| `url` | `text` | External image URL (url-sourced rows only) |
| `storage_key` | `text` | Object storage key (storage_key-sourced rows only) |
| `page_number` | `smallint` | 1-based PDF page the image was extracted from (storage_key-sourced only) |
| `chapter_position` | `smallint` | 1-based reader chapter position, `detect_chapters()` convention (storage_key-sourced only) |
| `alt_text` | `text` | Alt text from `![alt](url)` (url-sourced) |
| `caption_text` | `text` | Adjacent caption/credit line, if any (either source — PDF captions via `caption_for_page()`) |
| `caption_category` | `varchar(30)` | `own_or_private_archive` / `agency` / `creative_commons` / `public_domain` / `stock` / `illustrative` / `image_credit` / `other` / `image_description` (`article_quality.photo_caption_candidates` / `PHOTO_SOURCE_PENALTY_WEIGHTS`) — url-sourced only |
| `is_stock_photo` | `boolean NOT NULL DEFAULT false` | `caption_category == 'stock'` at extraction time (url-sourced only) |
| `created_at` | `timestamp` | Row creation timestamp |

**Index:** `document_id`.

### Table: `public.document_links`

Typed, directed link between two library documents ([ADR-026](../../docs/adr/adr-026-document-to-document-links.md), `library/document_links_service.py`). One row per `(from_document_id, to_document_id, relation)`; the reader renders it from both endpoints with side-specific phrasing.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | |
| `from_document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE) — subject of the relation |
| `to_document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE) — object of the relation |
| `relation` | `varchar(30) NOT NULL` | Code-side vocabulary: `references`, `discusses`, `summarizes`, `updates`, `translates`, `responds_to`, `related`, `duplicates` |
| `note` | `text` | Optional human annotation (≤500 chars) |
| `status` | `varchar(20) NOT NULL DEFAULT 'confirmed'` | `proposed` (auto-detected, awaits accept) / `confirmed` / `rejected` (kept so the detector does not re-propose) |
| `detection_method` | `varchar(20) NOT NULL DEFAULT 'manual'` | `manual` / `url_mention` / `llm` |
| `created_by_user_id` | `integer` | FK → `users.id` (`SET NULL`) |
| `created_at` / `decided_at` | `timestamp` | |

**Constraints:** `CHECK (from_document_id <> to_document_id)`, `UNIQUE (from_document_id, to_document_id, relation)`. **Indexes:** `(from_document_id, status)`, `(to_document_id, status)`.

### Table: `public.infra_geometries`

Overpass API lookup cache for linear infrastructure (`library/overpass_client.py`) — same philosophy as `geocode_cache`: one live call ever per distinct query string, clean misses cached as `resolved=false` (transport failures are NOT cached). Populated during `POST /website_entities` for place entities the geocoder checked but rejected ("Baltic Pipe" has no point hit but has an OSM route).

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `query` | `text NOT NULL UNIQUE` | Entity name as queried |
| `resolved` | `boolean NOT NULL` | Overpass matched a named pipeline |
| `kind` | `varchar(30)` | `pipeline` (future: power_line, …) |
| `substance` | `varchar(30)` | OSM `substance` tag: `gas` / `oil` / … |
| `name` | `text` | OSM name of the matched feature |
| `wikidata_qid` | `varchar(20)` | OSM `wikidata` tag when present |
| `geojson` | `jsonb` | Simplified GeoJSON MultiLineString (≤200 points per line) rendered on the reader map |
| `provider` | `varchar(20) DEFAULT 'overpass'` | Data source |
| `created_at` | `timestamp` | Row creation timestamp |

### Table: `public.geocode_cache`

Geocoder response cache (NER stage 3, `library/place_verification.py` + `library/locationiq_client.py`). One row per distinct query string ever sent to LocationIQ (free tier: 5000 req/day) — negative results are cached too, so a name is never geocoded twice.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `query` | `text NOT NULL UNIQUE` | The place name as queried (entity base form) |
| `resolved` | `boolean NOT NULL` | Geocoder returned a hit AND it passed the match-quality check (`is_plausible_match()` — rare Polish exonyms fuzzy-match to wrong places, so a bare hit is not proof) |
| `display_name` | `text` | Hierarchical name from the geocoder (e.g. "Kyiv, Ukraine") |
| `lat` / `lon` | `numeric(9,6)` | Coordinates (map markers in `/read/:id`) |
| `osm_class` / `osm_type` | `varchar(50)` | OSM classification of the hit |
| `importance` | `real` | Geocoder relevance score |
| `raw` | `jsonb` | First hit as returned by the provider (diagnostics/tuning) |
| `provider` | `varchar(20) NOT NULL DEFAULT 'locationiq'` | Geocoding provider |
| `created_at` | `timestamp` | Row creation timestamp |

### Tables: `public.persons`, `public.person_aliases`, `public.document_persons`

Person entity model (NER stage 4, `library/person_registry.py` + `library/wikidata_client.py` — see [ADR-037](../../docs/adr/adr-037-person-registry-dedicated-tables.md)). A relational model instead of tags because two people can share a name and one person appears under many spelling variants.

- **`persons`** — one row per real person: `uuid` (unique), `canonical_name` (pg_trgm GIN index), `wikidata_qid` (unique, NULL for people without a Wikidata entry), `description` (occupation/known-for — disambiguation context), `created_at`.
- **`person_aliases`** — spelling variants seen in articles (inflection, initials): `person_id` FK (CASCADE), `alias` (pg_trgm GIN index), UNIQUE `(person_id, alias)`.
- **`document_persons`** — document↔person M:N + extraction metadata: `document_id`/`person_id` FKs (CASCADE), `raw_mention` (base form detected by NER), `confidence` (`wikidata_matched` — Wikidata human entity + LLM context match / `alias_matched` — existing alias or canonical name matched / `manual_review` — new or uncertain person, review queue / `manual_confirmed` — human approved), UNIQUE `(document_id, person_id)`.

### Table: `public.ner_exclusions`

NER false-positive suppression dictionary, applied in `library/entity_service.py` at entity-refresh time — a matched entity is dropped before it lands in `document_entities`, so it never reaches person resolution or place verification. Typical rules: "Taliban" detected as `persName` (an organization), STT artifacts like "Starling"/"starlinek" (the Starlink device). Managed via `GET/POST/DELETE /ner_exclusions`; rules are added from the editor's EntitiesPanel (🚫 button) and reviewed on `/persons-review`.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `entity_text` | `text NOT NULL` | Matched case-insensitively against the aggregated entity base form |
| `entity_type` | `varchar(20) NOT NULL DEFAULT '*'` | `persName` / `geogName` / `placeName` / `*` (all types) |
| `scope` | `varchar(10) NOT NULL DEFAULT 'global'` | `global` (every document), `author` (only documents whose `documents.byline` matches) or `document` (only `document_id`) |
| `document_id` | `integer` | FK → `documents.id` (CASCADE); required when `scope='document'` (migration `d3b8f1a6c924`) |
| `author` | `text` | Author the rule is limited to (required when `scope='author'`, CHECK constraint) |
| `note` | `text` | Optional human note (why excluded) |
| `created_at` | `timestamp` | Row creation timestamp |

**Indexes:** unique on `(LOWER(entity_text), entity_type, scope, COALESCE(LOWER(author), ''), COALESCE(document_id, 0))`.

### Table: `public.discovery_sources`

Discovery-source lookup — how the user found a document (`own`, a newsletter, a friend); a recommendation channel, NOT the content author. `documents.discovery_source_id` references `id` (stage 11d normalization — the old name-based `fk_source` with `ON UPDATE CASCADE` is gone; renaming a source now only edits this row, documents follow via the id); deletes are restricted (API allows DELETE only when no documents use the source — deactivate instead). Managed via `GET/POST /sources`, `PATCH/DELETE /sources/<id>` and the React `/sources` page; the Chrome extension loads the active list and can add new sources — the HTTP wire format keeps the NAME (`source` field). Unknown names arriving through any write path (imports, feeds, DynamoDB sync) are auto-created by `Document.set_discovery_source()` in `library/db/models.py`.

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `name` | `varchar UNIQUE NOT NULL` | Source name (the HTTP wire format value) |
| `description` | `text` | Optional human note (what the source is) |
| `url` | `text` | Optional source website |
| `is_active` | `boolean NOT NULL DEFAULT TRUE` | Inactive sources stay valid on existing documents but disappear from pickers (`GET /sources?active=1`) |

### Tables: `public.search_interpretation_logs`, `public.llm_pricing`, `public.llm_usage_logs`

Search audit and LLM usage accounting (stage 2 of [docs/search-contract.md](../../docs/search-contract.md); Alembic only, no init scripts — migrations `d3e4f5a6b7c8`, `e4f5a6b7c8d9`; ORM in `library/db/models.py`).

- **`search_interpretation_logs`** — one row per attempt to interpret a natural-language search query: `raw_query`, model/parser/prompt versions, raw LLM response, normalised `parsed_query` JSONB, `status` (CHECK: `parsed`/`ambiguous`/`invalid_json`/`validation_error`/`llm_error`/`fallback`), safe error code/message, latencies, result count, user feedback (`feedback_verdict` CHECK: `correct`/`partially_correct`/`incorrect`, comment, `corrected_query` JSONB). Retention per [ADR-017](../../docs/adr/adr-017-search-rebuild-scope-decisions.md): `expires_at NOT NULL DEFAULT now() + 90 days` (indexed; cleanup job to be added later).
- **`llm_pricing`** — versioned price list, provider-agnostic. Rows are immutable facts: a price change is a NEW row with a new `pricing_version`, never an UPDATE. Partial unique index allows at most one open-ended (`effective_to IS NULL`) row per provider/model. Seeded with confirmed CloudFerro rates: `cloudferro-bielik-2026-07-18` (0.56 EUR/1M in and out) and `cloudferro-bge-2026-07-18` (0.50 PLN net/1M).
- **`llm_usage_logs`** — one row per LLM/embedding call regardless of provider: correlation ids (optional FK to `search_interpretation_logs`, `ON DELETE SET NULL`), `operation`/`provider`/`model`, token counts (facts, stored even without a price), `credits_used`, denormalised pricing snapshot (`pricing_mode`, `pricing_version` FK, per-million rates), `cost_amount NUMERIC(18,10)` + `cost_currency` + `cost_status` (CHECK: `reported`/`estimated`/`allocated`/`unknown`), success/error, `called_at`, `latency_ms`. Money is NUMERIC/Decimal only — never float. Currencies differ per row (EUR/PLN/USD); aggregates must not sum across currencies without explicit conversion. Cost math lives exclusively in `library/llm_usage/pricing.py`.

Reader identity and API key tables (`users`, `user_reading_progress`, `user_document_notes`, `api_keys` — init scripts 19-20) are out of scope for this section; see `library/reader_routes.py`, `library/auth.py` and `library/db/models.py` for their definitions.

### Prompt provenance for decisions and source evidence

Revision `c6a9f205d7e4` adds nullable prompt provenance on decision-service events, source attribution and source
relationship approvals. Relation evidence reuses its extraction version and adds the verification label and outcome.
Existing evidence keeps its prior label and has no verification status.

### Tables: `public.publishers`, `public.publisher_domains`

Stage 7A search registry (migration `f5a6b7c8d9e0`). `publishers` stores the publication portal; `publisher_domains.domain` is globally unique and maps a normalized hostname to one publisher. `documents.publisher_id` is nullable (`ON DELETE SET NULL`, indexed). Migration backfills one bootstrap publisher per normalized hostname extracted from `documents.url`; its initial canonical name is the domain. This concept is separate from `sources` (discovery channel) and `information_sources` (claim/reporting provenance).

## Document Processing States

The `processing_status` column tracks a document through its processing pipeline (defined in `backend/library/models/stalker_document_status.py`):

```
URL_ADDED → DOCUMENT_INTO_DATABASE → NEED_CLEAN_TEXT → NEED_CLEAN_MD → TEXT_TO_MD_DONE
    → MD_SIMPLIFIED → READY_FOR_EMBEDDING → EMBEDDING_EXIST
```

Special states:
- `NEED_TRANSCRIPTION` / `TRANSCRIPTION_IN_PROGRESS` / `TRANSCRIPTION_DONE` — for audio/video content
- `NEED_MANUAL_REVIEW` — automatic text cleanup failed; needs manual removal of ads, comments, and spam
- `ERROR` / `TEMPORARY_ERROR` — processing failed (details in `processing_error_code`)

**Invariant — `processing_error_code` must be reset on every successful transition.** The field only means something while the document is in an error state (`ERROR`/`TEMPORARY_ERROR`); once a retry succeeds and `processing_status` moves on, any code that sets `processing_error_code` on failure MUST also clear it (`StalkerDocumentStatusError.NONE.name`) on the corresponding success path in the same function. Otherwise the error becomes sticky forever — a later retry that succeeds leaves the stale value in place because nothing overwrites it. `Document.validate()` in `db/models.py` follows this correctly (resets to `NONE` at the top before re-evaluating). `library/youtube_processing.py` did **not** follow it for `CAPTIONS_FETCH_ERROR`/transcription errors until this was fixed (2026-07-04) — a retry that fetched captions successfully left `CAPTIONS_FETCH_ERROR` from an earlier failed attempt in place indefinitely. When adding a new failure/retry branch to any pipeline step, always pair the error-setting line with a reset on the success path.

## Document Types

The `document_type` column (defined in `backend/library/models/stalker_document_type.py`):
- `movie` — video content
- `youtube` — YouTube video
- `link` — bookmark/reference link
- `webpage` — full webpage content
- `text_message` — plain text input
- `text` — generic text document
- `email` — imported email (Gmail import)
- `social_media_post` — social media post
- `obsidian_note` — read-only import of an existing Obsidian vault note (`library/obsidian_reimport_service.py`, Epic 42), not written back to by the app

## Docker Setup

**Image:** Custom image built from `postgres:18-bookworm` with `postgresql-18-pgvector` package installed (see `infra/docker/Postgresql/Dockerfile`).

**Compose service** (`infra/docker/compose.yaml`):
- Image: `lenie-ai-db:latest` (must be built locally first)
- Port mapping: `5433:5432` (host:container)
- Volume: `lenie-ai-db-data-3` for persistent storage
- Default password: `postgres` (development only)

Build the database image:
```bash
docker build -f infra/docker/Postgresql/Dockerfile -t lenie-ai-db:latest .
```

## Application Access

The backend accesses the database via SQLAlchemy ORM. Key files:
- `backend/library/db/models.py` — ORM models (`Document`, `DocumentEmbedding`, lookup table models)
- `backend/library/db/engine.py` — engine & session factories (`get_session`, `get_scoped_session`)
- `backend/library/document_repository.py` — query layer (list, search, vector similarity)

Connection configured via environment variables: `POSTGRESQL_HOST`, `POSTGRESQL_DATABASE`, `POSTGRESQL_USER`, `POSTGRESQL_PASSWORD`, `POSTGRESQL_PORT`.

## Known Issues

- The `langauge` typo in `document_embeddings` was fixed — column renamed to `language` (migration: `08-fix-language-typo.sql`).
- The `embedding` column uses the dimensionless `halfvec` type, so models with different dimensions share the table. There is no vector index (ADR-020).

### Contact photo metadata

`contact_photos` keeps `storage_key` as its primary key and adds a unique,
non-null UUID `id` (server default `gen_random_uuid()`), `subject_kind`
(people/no_people/unknown), nullable nonnegative `people_count`, and
`classification_revision`. Descriptions remain photo properties.
`contact_photo_links` has composite PK (`contact_id`, `storage_key`), nullable
`depicts_contact`, `revision`, and `created_at`. Contact deletion cascades to
links; avatar replacement retains them. Migration `b7e41c9a620d` backfills all
current contact avatars and photo UUIDs; downgrade removes only these additions.
