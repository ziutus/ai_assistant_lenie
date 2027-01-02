# Backend Imports — CLAUDE.md

Standalone CLI scripts that add or manage documents in the Lenie database, bypassing the REST API. Covers single-item ad-hoc tools, bulk import pipelines, and a few standalone helper tools that do not touch the database at all.

## Scripts

### `backfill_concept_mentions.py`

Detect existing registry concept names/aliases in `document_ner_text(doc)` (the same input as NER refresh).
Print document id/title, concept, count, surfaces and skip reasons. Dry-run performs no writes; `--apply` adds
only concept rows/confirmed links and commits per document. No NER, LLM or registry creation.
From `backend/`: `PYTHONPATH=. python imports/backfill_concept_mentions.py [--document-id 11334] [--apply]`.

| Script | Purpose | DB Access |
|--------|---------|-----------|
| `wikidata_relations.py` | Existing persons ordered by document count; Wikidata relation proposals, `--limit`, `--person-id`, `--delay` | ORM; dry-run by default, `--apply` writes proposals only |
| `backfill_llm_costs.py` | Price historical unknown LLM costs using prices valid on the call date; optional provider/model filters and batched updates | ORM (SQLAlchemy); dry-run by default, writes only with `--apply` |
| `rebuild_image_catalog_from_extracted.py` | One-document pilot: reconstruct missing URL image catalog from original `text_extracted` | ORM (SQLAlchemy); reads in dry-run, writes only with `--apply` |

### `outline_chunk_preview.py`

Read-only preview of outline-aligned chunks for a YouTube transcript without
`chapter_list`. Requires non-empty `text` and approved `outline_md` with `###`
topic headings. Fetches only `GET /website_get?id=<id>` using `LENIE_API_KEY`
as the `x-api-key` header (default base URL: `http://192.168.200.7:5055`).
Document access is REST-only; there are no REST writes or database connections.

With `--quotes FILE.json`, reads `{"starts": [{"id": 0, "sentence": "Exact sentence."}]}`
from the session model (zero-based topic IDs; `null` for uncertain sentences).
This path skips the LLM entirely and needs no provider, Vault or DB configuration.
`--emit-anchors` prints the validated version-1 payload JSON to stdout and sends
the human-readable preview to stderr, so stdout can be saved as UTF-8 JSON.
The payload binds anchors to the SHA-256 of the exact `outline_md`. Quotes are
validated against the source transcript, then located in filler-cleaned text to
match production step 7. Quotes retain their original wording in the payload.

Without `--quotes`, uses CloudFerro Bielik (`Bielik-11B-v3.0-Instruct`, normal provider configuration)
to quote topic starts, then validates exact or whitespace/diacritic-normalised
matches. The CLI suppresses `ai_ask`'s automatic database usage recorder within
this single-threaded preview process. Running it makes paid LLM requests but
does not persist chunks, headings, analysis runs, or usage records.

All transcript windows are examined with overlap. Ambiguous, missing, and
out-of-order boundaries are dropped; the first retained topic starts at zero
to absorb the introduction. Headings snap backwards to line/sentence starts;
collisions fail explicitly. The existing chapter splitter caps long topics,
then chunks under 1000 characters merge backwards (for the first chunk,
forwards) when the combined text fits `--chunk-size`, including separators.
Unmergeable small chunks remain visible. Invalid LLM JSON fails explicitly.

**Running** (from `backend/`, with `PYTHONPATH=.` and `LENIE_API_KEY` set):
```bash
python -X utf8 imports/outline_chunk_preview.py 10458
python -X utf8 imports/outline_chunk_preview.py 10458 --quotes tmp/starts.json --emit-anchors
python -X utf8 imports/outline_chunk_preview.py 10458 --chunk-size 5000 --base-url http://192.168.200.7:5055
```

Prints old size-based and new outline-based chunk counts, lengths, first 100
and last 80 characters, plus retained/dropped topic offsets. This is a diagnostic
only; it never saves the payload. After explicit approval, the skill can store it
via REST. `create_run` uses stored matching-hash anchors when real chapters are
absent and speaker labeling has not restructured the transcript. Fewer than two
located topics are reported as a size-based fallback.

### `check_pdf_text_layer.py`

Diagnostic for the book-PDF-import workflow: extracts text page-by-page with `pypdf` and reports what fraction of pages come back empty/near-empty. A high empty-page ratio means the PDF is scanned images with no embedded text layer and needs OCR (`test_code/ocr_mistral.py`, Mistral OCR API); a low ratio means the text layer can be used directly (no OCR cost/latency needed) before running it through `book_normalize.py` / `extract_references.py` and the rest of the chapter-based analysis pipeline. **Does not touch the Lenie database.**

**Running:**
```bash
cd backend
python imports/check_pdf_text_layer.py path/to/book.pdf                  # full scan, all pages
python imports/check_pdf_text_layer.py path/to/book.pdf --sample 40      # quick check, 40 evenly-spaced pages
python imports/check_pdf_text_layer.py path/to/book.pdf --show-sample 5  # also print 5 sample pages' text for manual QA
```

Exit code `0` when the text layer looks usable (`TEXT_LAYER_OK`), `1` otherwise (`OCR_NEEDED` or `UNCERTAIN`) — usable in scripts/CI-style checks.

### `project_cards_parse.py`

Turns a directory of one-card-per-file PDFs (`NNN - Title.pdf`, the three-digit prefix is the card number) into `cards.json` (one record per card: age/time/difficulty as numbers, materials/tools/steps/troubleshooting/variants, `needs_adult`, `flags`) and `review.csv` (a `;`-separated summary for Excel, one row per card with the flags). Thin wrapper over `library/project_card_parser.py`, which recognises the fixed card layout from the text layer plus font sizes — no OCR. A PDF that fails to parse becomes a `PARSE_ERROR` record instead of aborting the run. The `flags` are heuristics for a human (an item used in a step but not listed, a hazardous tool with no adult mentioned, ...); they never change the content. **Does not touch the Lenie database or the network.** Parsing 100 PDFs takes a few minutes (a 2000 pt-tall page per card is slow in PyMuPDF's `dict` mode).

Send the result to Lenie with `POST /project_cards/import` (`{"cards": [...]}`, see `backend/CLAUDE.md` "Project cards"); a card already marked `reviewed` is not overwritten by an unreviewed import. A card layout that differs from the Robotyka series needs its own tuned constants (title/tagline font sizes, section headers) — copy the module rather than loosening these.

**Running:**
```bash
cd backend
PYTHONPATH=. python -X utf8 imports/project_cards_parse.py "H:/path/to/cards"                       # writes tmp/project_cards/out/
PYTHONPATH=. python -X utf8 imports/project_cards_parse.py "H:/path/to/cards" --out-dir tmp/project_cards/out
```

### `project_cards_family_parse.py`

Parses ONE card-book PDF (a single file holding every card, one per page) into `cards.json` + `review.csv`; thin wrapper over `library/project_card_family_parser.py`. `--series` and `--kind experiment|craft|puzzle` are required; `--age-min/--age-max` apply the book's cover age to every card (the cards themselves carry none; the import then flags `age_from_cover`). Prints `cards=N flagged=M` plus an inventory `header;role;count` of every distinct section header so the role mapping can be reviewed, and exits 1 when the numbering has gaps/duplicates. No DB, no network. Parsing a 200-page book takes a few seconds. Send the result with `POST /project_cards/import` and store the book PDF once with `POST /project_cards/series_pdf`.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/project_cards_family_parse.py "H:/path/pl_150-Logic-Brain-Teaser-Challenges.pdf" --series "Laboratorium Logiki" --kind puzzle --age-min 6 --age-max 12
PYTHONPATH=. python -X utf8 imports/project_cards_family_parse.py "H:/path/pl_200-Home-Science-Experiments.pdf" --series "Domowe Eksperymenty Naukowe" --kind experiment
```

### `book_import_pdf_<slug>.py` (one script per book)

Every book gets its own thin CLI script — `book_import_pdf_twierdza_linux.py` is the first/reference one. All the actual logic lives in `library/book_pdf_import.py` (pure functions on bytes/text with no filesystem assumptions beyond receiving the PDF as bytes, so the same code can later run from a worker/job instead of a developer machine — see `docs/deployment/nas/storage-and-jobs-migration-plan.md` Etap 3 "thin CLI wrapper" pattern) and is fully parameterized — there's no universal PDF signal for "this line marks a new chapter" or "this is a subheading", so each book's own script hardcodes its tuned values as CLI defaults (title, byline, `--chapter-regex`, `--heading-font-prefix`/`--heading-min-size`), all still overridable via CLI for one-off experiments. A new book means copying the pattern into `book_import_pdf_<slug>.py` with its own constants, not editing the shared library.

Extracts per-page text via **PyMuPDF (fitz)** (run [`check_pdf_text_layer.py`](#check_pdf_text_layerpy) first — no OCR step here; PyMuPDF was picked over `pypdf`/`pdfplumber` after a real comparison, see `docs/pdf-library-comparison.md` — notably PyMuPDF is AGPL-3.0/commercial-licensed, fine for this private non-SaaS use but flagged for re-evaluation before any hosted offering), detects chapter boundaries via a case-insensitive regex marker (`--chapter-regex`; `book_import_pdf_twierdza_linux.py`'s default matches the `// ROZDZIAŁ NNN //` / `// Rozdział NNN //` running-head style used by Sekurak books — small-caps fonts render as true mixed case in PyMuPDF, unlike `pypdf` which normalized to uppercase), strips repeated running heads/page numbers, joins words split by a soft hyphen (U+00AD) at a line wrap, inserts a paragraph break after a short line ending in sentence-final punctuation or before a bullet marker (additive only — never merges/drops a line, so code/config samples are never rewritten even where the heuristic misses a boundary), and **escapes any stray `#`/`##`-prefixed lines in body text** (shell/config code samples in technical books commonly start with `# comment` — without escaping, `library/text_functions.py`'s `detect_chapters()` mistakes hundreds of these for real H1 headers and swamps the real chapter markers; found the hard way importing doc 9332, "Twierdza Linux"). Also detects book subheadings via PDF font metadata (`detect_heading_texts(pdf_bytes, font_prefix, min_size)` — a line counts only when every span on it shares a distinct "display" font family at a size clearly above body text) and marks them `### <title>` so they don't visually blend into the surrounding paragraph in the reader — safely below `detect_chapters()`'s H1/H2 threshold. Creates a `Document` (`document_type='text'`, synthetic `url` like `file:///ksiazki/<slug>.pdf`) with the resulting chapter-marked markdown in `text_md`, and stores the original PDF bytes through `library/storage.py`'s `ObjectStorage` abstraction (not a raw file write) so switching `STORAGE_BACKEND` to MinIO later needs no pipeline changes.

**Image extraction** (`extract_page_images()`, on by default, `--no-images` to skip): pulls embedded illustrations out of the PDF via PyMuPDF, deduplicated by xref (a running-head logo/icon reused across dozens of pages keeps only its first occurrence) and filtered by minimum pixel dimensions/byte size to drop decorative furniture. Each kept image is stored via `ObjectStorage` under `documents/<uuid>/images/<n>.<ext>` and written to `document_images` (`storage_key`-sourced rows — see `library/document_images.py`) with a `[imgN]` marker inserted into `text_md` right before its page's figure caption line (detected by `caption_for_page()`, e.g. "Rysunek 5. ..."), or appended at the end of the page when no caption line is found. `chapter_position` on each image row is computed to match `library.text_functions.detect_chapters()`'s own numbering exactly (including its "(wstęp)" pseudo-chapter for front-matter text before the first real header) — a mismatch here means images attach to the wrong reader chapter.

**Data access: ORM (SQLAlchemy)** via `get_session()`, only when `--apply` is passed.

**Running:**
```bash
cd backend
python imports/book_import_pdf_twierdza_linux.py book.pdf                              # dry-run: chapter + image preview, no DB writes
python imports/book_import_pdf_twierdza_linux.py book.pdf --apply                       # creates the Document
python imports/book_import_pdf_twierdza_linux.py book.pdf --show 3
python imports/book_import_pdf_twierdza_linux.py book.pdf --no-images --apply           # skip image extraction
python imports/book_import_pdf_twierdza_linux.py other.pdf --title "..." --byline "..." --chapter-regex "..." --heading-font-prefix "..." --heading-min-size 11  # override for a one-off experiment
```

**Arguments** (defaults shown are `book_import_pdf_twierdza_linux.py`'s own; a new book's script hardcodes its own):
- `--title TEXT`, `--byline TEXT`, `--source NAME` (default `own`)
- `--url URL` — override the synthetic `file:///ksiazki/<slug>.pdf` URL
- `--chapter-regex REGEX` — override the chapter marker pattern
- `--heading-font-prefix TEXT` / `--heading-min-size FLOAT` — override subheading detection
- `--show N` — how many detected chapters to print in dry-run preview (default 5)
- `--no-images` — skip image extraction (default: extraction on)
- `--apply` — write to the database (default: dry-run only)

After import, run [`extract_references.py`](#extract_referencespy) for book footnotes, then the usual per-chapter analyses (`extract_time_periods.py`, `extract_tones.py`, `select_control_questions.py`) and chunk review via `/chunks/:id`.

### `book_import_recipes_insulinoopornosc.py`

Cookbook counterpart to `book_import_pdf_<slug>.py`: instead of one `Document` per book it parses a cookbook PDF ("Insulinooporność. Szybkie dania", ebookpoint) into **one recipe per entry** via `library/recipe_book_parser.py` (pure functions: title → `•` ingredient block → method paragraph; meal-plan titles `obiad: … – 2 porcje` and plain titles; labelled sub-blocks such as "spód"; dishes repeated across the 3-month meal plan are merged by normalised title and every serving slot is kept in `occurrences`). The ebookpoint licence watermark (buyer name/e-mail/id) is stripped from every page. The book's own constants (recipe page ranges, week start pages, the printed "Indeks przepisów" pages used as a completeness check) live in the script; a different cookbook needs its own wrapper. Currently **dry-run only** — prints counts, a comparison with the book's index and, with `--show N` / `--dump FILE`, the recipes rendered as markdown; nothing is written to the database.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/book_import_recipes_insulinoopornosc.py book.pdf
PYTHONPATH=. python -X utf8 imports/book_import_recipes_insulinoopornosc.py book.pdf --show 3 --dump tmp/recipes.md
```

### `book_extract_images.py`

Backfill counterpart to `book_import_pdf_<slug>.py`'s image extraction, for books imported before it existed. Re-derives per-page chapter positions by rebuilding markdown from the PDF (`build_book_markdown()`), but **never writes that markdown back** — the document's real `text_md` may already have been edited by `extract_references.py` (footnotes cut out), and overwriting it would lose that work. For the same reason this backfill never inserts `[imgN]` markers; images land in the reader's collapsible "Ilustracje" section instead of inline (`GET /document/<id>/chapter/<pos>`'s `inline` flag on each image). Also uploads the source PDF to storage if it isn't already there — a book imported while local storage writes were silently failing (permissions) never got its PDF saved at all. Uses `library/book_pdf_import.py`'s default heading font/size (Twierdza Linux's) — pass a different book's PDF and the subheading detection (cosmetic only, doesn't affect chapter_position) just won't match, which is harmless since this script never writes the rebuilt markdown anywhere.

**Data access: ORM (SQLAlchemy)** via `get_session()`, only when `--apply` is passed.

**Running:**
```bash
cd backend
python imports/book_extract_images.py --id 9332 --pdf "C:\...\twierdza-linux.pdf"           # dry-run
python imports/book_extract_images.py --id 9332 --pdf "C:\...\twierdza-linux.pdf" --apply
```

**Arguments:**
- `--id N` (required) — document id of the already-imported book
- `--pdf PATH` (required) — path to the original PDF file
- `--chapter-regex REGEX` — override the default `// ROZDZIAŁ NNN //` marker pattern
- `--apply` — write to storage/database (default: dry-run only, prints per-chapter image counts)

### `dynamodb_sync.py`

Incremental sync of documents from AWS DynamoDB and S3 webpage content to the local Docker PostgreSQL. No VPN, EC2, or RDS needed — uses standard AWS API access over the internet.

**Resource discovery via SSM Parameter Store.** DynamoDB table name and S3 bucket name are resolved from SSM using the project/environment convention (`/{project}/{env}/dynamodb/documents/name`, `/{project}/{env}/s3/website-content/name`). CLI overrides (`--table`, `--bucket`) skip the SSM lookup.

**Data access: DynamoDB + S3 → ORM (SQLAlchemy)**. Reads from DynamoDB (DateIndex GSI) and S3, writes via `DocumentService.import_document()`. Run history is recorded in `import_logs` via `ImportLogTracker`.

**How it works:**
1. Resolves DynamoDB table name and S3 bucket from SSM Parameter Store (or CLI overrides)
2. Resolves an exact incremental watermark with second precision. By default it uses the UTC start time of the latest successful run; using the start rather than finish prevents losing items created while that run was querying DynamoDB.
3. Queries UTC `DateIndex` partitions day-by-day, handles pagination, then retains records with `created_at >= watermark`. The partition key `created_date` is always a UTC calendar date, independent of workstation time.
4. For each item, checks if URL already exists in local PostgreSQL (duplicate detection via `Document.get_by_url()`)
5. For `webpage` type items with `uuid`: fetches `{uuid}.txt` and `{uuid}.html` from S3 into memory
6. Inserts new documents via `DocumentService.import_document(skip_if_exists=True)`
7. After insert, saves S3 content to cache as `{CACHE_DIR}/markdown/{doc.id}/{doc.id}.html` (same convention as `document_prepare.py`, so downstream tools can reuse cached files without re-downloading from S3)
8. For webpages: converts HTML to markdown (`_step_1_all.md`) and runs LLM article extraction (CloudFerro primary, ARK Labs fallback) unless `--skip-llm`. On successful extraction, persists `text_extracted` (raw LLM output, pre-clean) and `text_md` (after `article_cleaner.clean_article_text()`) on the document, and replaces the document's `document_images` rows (`library/document_images.py`) — `--skip-llm` and failed extraction leave both fields untouched
9. Sets `processing_status` to `DOCUMENT_INTO_DATABASE` (with S3 content) or `URL_ADDED` (without)

**DynamoDB → PostgreSQL field mapping:**
- `url` → `url`, `type` → `document_type`, `title` → `title`, `language` → `language`
- `source` → `source` (default "own"), `note` → `note`, `paywall` → `paywall`
- `chapter_list` → `chapter_list`, `s3_uuid` → `uuid` (backward-compat: reads both `uuid` and `s3_uuid` from DynamoDB), `created_at` → `ingested_at` (historical DynamoDB items keep the old field name)
- S3 `{uuid}.txt` → `text`, S3 `{uuid}.html` → `text_raw`

**Running:**
```bash
cd backend
./imports/dynamodb_sync.py                                  # exact timestamp from latest successful run, UTC
./imports/dynamodb_sync.py --since 2026-02-20T14:30:00Z     # explicit UTC timestamp
./imports/dynamodb_sync.py --since 2026-02-20T15:30:00 --timezone Europe/Warsaw
./imports/dynamodb_sync.py --since 2026-02-20               # midnight in --timezone
./imports/dynamodb_sync.py --since 2026-02-20 --dry-run
./imports/dynamodb_sync.py --since 2026-02-20 --limit 10
./imports/dynamodb_sync.py --since 2026-02-20 --skip-s3
./imports/dynamodb_sync.py --since 2026-02-20 --env dev --project lenie
```

**Arguments:**
- `--since ISO-8601` (optional) — inclusive date/time watermark. A date means midnight; a naive timestamp is interpreted in `--timezone`; a timestamp with offset or `Z` keeps its own offset. If omitted, the start timestamp of the latest successful run is used with second precision.
- `--timezone IANA_ZONE` — working timezone for parsing naive `--since` values and displaying the automatic watermark (default: `UTC`; example: `Europe/Warsaw`). DynamoDB partitions remain UTC regardless of this option.
- `--dry-run` — preview only, no DB writes or S3 downloads
- `--limit N` — max documents to sync (for testing)
- `--skip-s3` — metadata only, skip S3 file downloads
- `--skip-llm` — skip LLM article extraction (still converts HTML to markdown)
- `--project CODE` — project code for SSM path (default: `lenie`)
- `--env ENV` — environment for SSM path (default: `dev`)
- `--table TABLE` — DynamoDB table name override (skips SSM lookup)
- `--bucket BUCKET` — S3 bucket name override (skips SSM lookup)
- `--data-dir PATH` — cache dir for S3 files (default: `os.path.join(CACHE_DIR, 'markdown')`)
- `-y`, `--yes` — skip confirmation prompt (for automation)

Before executing any operations, the script displays source (AWS profile, region) and target (PostgreSQL host/db/port/user) information, then asks for confirmation (`Continue? [Y/n]`, Enter accepts). Use `-y` to skip the prompt.

**UTC and incremental safety:** DynamoDB uses `created_date` as a UTC partition key and `created_at` as the precise creation timestamp. PostgreSQL import-log timestamps are also interpreted as UTC. The next automatic run starts inclusively from the previous successful run's `started_at`, not `finished_at`. This intentionally re-reads a small overlap, preventing an item written during the prior query from falling behind its watermark. URL deduplication makes this overlap idempotent. `--timezone` affects parsing and display only; comparisons and DynamoDB partition selection always use UTC.

**SSM parameters used:**
- `/{project}/{env}/dynamodb/documents/name` — DynamoDB table name
- `/{project}/{env}/s3/website-content/name` — S3 bucket for webpage content

**Prerequisites:**
- PostgreSQL database must be accessible (local Docker on port 5433) — not required for `--dry-run` with explicit `--since`
- `.env` file with `POSTGRESQL_*` variables
- AWS credentials (via env vars or AWS profile) with SSM read, DynamoDB read, and S3 read access

### Legacy feed monitor (removed)

Feed monitoring was moved to `library/feed_parser.py`, `library/feed_monitor_service.py`, the REST API and `worker.py`. The former CLI, YAML seed and file-based review flow were removed. The historical notes below are migration context only; do not use those commands.

The former CLI feed monitor was removed. Feed sources and candidates now live in PostgreSQL and are handled by `library/feed_parser.py`, `library/feed_monitor_service.py`, the REST API and `worker.py`.

**Data access: ORM (SQLAlchemy)** via `DocumentService.import_document()`. Run history is recorded in `import_logs` via `ImportLogTracker`. DB connection is optional for `--check`/`--review` (only used to mark entries as NEW / IN DB).

**Feed types:**
- `youtube_channel` — YouTube channel Atom feed (built from `channel_id`)
- `wordpress` / `rss` — RSS 2.0 / Atom feeds
- `json_api` — JSON API (e.g. unknow.news `archiwum.json`), with per-feed `field_mapping`

**Modes:**
- `--list` — show configured feeds with type, language, project, tags, flags
- `--check` — list new items from all (or one) feeds; `--db` marks NEW / IN DB; `--ignored` shows only entries filtered out by skip patterns
- `--import` — import new items. Feeds with `auto_import: true` are imported without interaction; other feeds show a numbered list for interactive selection (`1,3,5`, `1-5`, `all`, `none`)
- The old interactive review actions were replaced by the REST API and Web UI. Use `.agents/skills/lenie-feed-review/SKILL.md` for the current workflow.

**Date cutoff priority** (per feed): explicit `--since` → last import date from DB (`auto_import` feeds only) → `last_checked` from `feeds_state.yaml` → default 14 days back. `--since` accepts `YYYY-MM-DD` or natural language (`"last 2 weeks"`, `"3 days ago"`) parsed via dateparser.

Feed configuration is stored in PostgreSQL `feed_sources`, including source URL, collection, tags, auto-import watermark and skip patterns.

**State:** check timestamps, errors and review decisions are stored in PostgreSQL.

**Running:**
```bash
cd backend
GET /feed_sources
POST /feed_sources/{id}/check
GET /feed_items?status=new
POST /feed_items/{id}/import
```

The Web UI exposes the same operations under **Feedy**, **Kuracja feedów** and **Joby**.

**Prerequisites:**
- `.env` with `POSTGRESQL_*` variables (for `--import`, and for `--check`/`--review` with `--db`)
- Network access to the configured feed URLs

### `article_browser.py` (removed 2026-07-24)

Formerly an interactive ORM-based browser/review tool for articles, and the data source the `/lenie-obsidian-note` skill shelled out to. Progressively hollowed out on 2026-07-24 as its responsibilities moved elsewhere, then deleted once nothing unique was left:
- `--meta`/`--dump`/`--dump-md`/`--runs`/`--chunks`/`--chunk-text` (JSON dump modes for `/lenie-obsidian-note`) → replaced by the backend REST API (`GET /website_get`, `/analysis_runs`, `/analysis_run/<id>/chunks`, `/document/<id>/control_questions`), used by the shared skill `.agents/skills/lenie-obsidian-note/references/workflow.md` (Claude Code and Codex).
- `[v]iew`/`[b]oundaries`/`[e]ncje`/`[m]ark review`/`[s]ave note`/`[w]rite to db` (`--review` actions) → duplicated the React web UI's `/webpage/:id` (edit form) and `/chunks/:id` (chunk review) pages (`EntitiesPanel`, `ArticleSourceComparison`, the chunk-based `document_analysis_service` pipeline).
- `[c]ompare` → duplicated `/lenie-obsidian-note`'s Step 3 ("Find related notes via index").
- The rest (`--list`, `--show`, `--notes`, and `--review`'s `[n]ext`/`[p]rev`/`[r]efresh`/`[d]one`/`[o]bsidian`/`[k]raje`/`[q]uit`) had no replacement when removed — full history and the deleted implementation are in git (`git log -- backend/imports/article_browser.py`).
- Obsidian vault path is currently hardcoded (`OBSIDIAN_VAULT` constant) — see backlog for moving it to config

### `youtube_add.py`

Ad-hoc CLI tool for processing a single YouTube video: adds it to the database, fetches metadata (title, language), downloads captions or transcription, and optionally generates an AI summary and/or runs the full Bielik LLM chunk analysis (`--analyze`).

**Data access: ORM (SQLAlchemy)** via `process_youtube_url()` from `library.youtube_processing`; with `--analyze` also `DocumentAnalysisService` from `library.document_analysis_service` + file exports from `library.analysis_exports`.

**How it works:**
1. Optionally authenticates Webshare proxy (checks bandwidth, disables if exhausted)
2. Calls `process_youtube_url()` with the provided URL and options
3. Prints a summary (ID, title, URL, language, state, text length, elapsed time)
4. With `--analyze`: runs `DocumentAnalysisService.create_run()` on the new document and exports MD/JSON/debug/HTML files to `.claude/exports/`. If analysis fails, the document stays in the database and the script prints the `youtube_batch_analyze.py` command to retry.

**Running:**
```bash
cd backend
python imports/youtube_add.py <URL>
python imports/youtube_add.py <URL> --language pl --note "..." --source own
python imports/youtube_add.py <URL> --summary --force
python imports/youtube_add.py <URL> --chapters-file chapters.txt -v
python imports/youtube_add.py <URL> --analyze                              # full pipeline in one command
python imports/youtube_add.py <URL> --analyze --speaker1 "..." --speaker2 "..."
```

**Arguments:**
- `url` — YouTube video URL (required)
- `--language CODE` — language code (e.g. `pl`, `en`); auto-detected if omitted
- `--note TEXT` — note to attach to the document
- `--source ID` — source identifier (default: `own`)
- `--chapters TEXT` — chapter list as inline text
- `--chapters-file PATH` — path to file with chapter list
- `--summary` — generate AI summary after processing
- `--force` — reprocess even if embeddings already exist
- `--no-proxy` — disable Webshare proxy
- `--analyze` — run Bielik LLM chunk analysis after processing (see [`youtube_batch_analyze.py`](#youtube_batch_analyzepy))
- `--model NAME` — LLM model for `--analyze` (default: `Bielik-11B-v3.0-Instruct`)
- `--speaker1 NAME` / `--speaker2 NAME` — `--analyze`: explicit speaker names (skips LLM speaker extraction)
- `--no-synthesis` — `--analyze`: skip the final synthesis step
- `-v`, `--verbose` — enable debug logging

**Prerequisites:**
- `.env` file with `POSTGRESQL_*` variables and LLM API keys
- Optional: `WEBSHARE_API_KEY` for proxy support
- For `--analyze`: `CLOUDFERRO_SHERLOCK_KEY` (Bielik)

### `youtube_backfill_author.py`

One-off backfill for the `byline` field (YouTube channel name) on videos added before `youtube_processing.py` started setting it automatically (`process_youtube_url()` sets the document byline from `youtube_file.author` on every new video). Queries `documents` for `document_type='youtube' AND byline IS NULL`, re-fetches metadata per video via `yt-dlp`, and commits per document.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/youtube_backfill_author.py --dry-run              # preview, no DB writes
python imports/youtube_backfill_author.py                        # full backfill
python imports/youtube_backfill_author.py --limit 20 --delay 2
python imports/youtube_backfill_author.py --no-proxy             # skip Webshare (was not needed in practice — no rate-limiting observed on a 10-video sample)
```

**Arguments:**
- `--dry-run` — preview only, no DB writes
- `--limit N` — max number of videos to process
- `--delay SECONDS` — sleep between requests (default: 1.5)
- `--no-proxy` — disable Webshare proxy
- `-v`, `--verbose` — enable debug logging

**Prerequisites:**
- `.env` with `POSTGRESQL_*` variables
- Optional: `WEBSHARE_API_KEY` for proxy support (see `youtube_add.py`)

### `extract_references.py`

Extracts book footnotes ("¹⁸ https://... (dostęp: ...)", "29 Eurostat.") out of a document's `text_md` into the `document_references` table (`library/references.py` — see there for the detection heuristics) and updates `text_md` to the cleaned text. Replace semantics — safe to re-run. **After `--apply`, re-run NER** for the document so entities are rebuilt from the clean text (footnote URLs used to become junk person entities).

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/extract_references.py --id 9204           # dry-run (default)
python imports/extract_references.py --id 9204 --apply
python imports/extract_references.py --id 9204 --show 30 # more dry-run samples
```

### `extract_time_periods.py`

Classifies the historical period a document's content is about ("współczesność", "zimna wojna", "starożytny Egipt") into the `document_time_periods` table (`library/time_periods.py`) — one LLM call per reader chapter for books, one for the whole document otherwise. Up to 3 periods per chapter (main period first), each with an approximate year range (BCE = negative) for future search filtering by period. Replace semantics — safe to re-run. Read back via `GET /document/<id>/time_periods`.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/extract_time_periods.py --id 9144 --dry-run     # preview, no DB writes
python imports/extract_time_periods.py --id 9144               # classify + store
python imports/extract_time_periods.py --id 9204 --chapter 37  # re-run one book chapter
```

### `extract_tones.py`

Classifies the emotional tone and language register of a document into the `document_tones` table (`library/tones.py`) — one LLM call per reader chapter for books, one for the whole document otherwise. Two separate axes per chapter: emotion (closed list: neutralny/radosny/smutny/gniewny/alarmistyczny/podniosły/refleksyjny + sentiment + intensity) and language register (formalny/potoczny/dziecinny/wulgarny/obraźliwy/ironiczny) — a joyful text written in childish language is emotion `radosny` + register `dziecinny`. Labels are validated against the closed lists (diacritic-tolerant). Replace semantics — safe to re-run. Read back via `GET /document/<id>/tones`; the reader shows the current chapter's tone in the "🎭 Ton rozdziału" sidebar panel.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/extract_tones.py --id 9144 --dry-run     # preview, no DB writes
python imports/extract_tones.py --id 9144               # classify + store
python imports/extract_tones.py --id 9204 --chapter 9   # re-run one book chapter
```

### `fix_duplicate_analysis_runs.py`

One-off cleanup for abandoned duplicate analysis runs — the state left behind before `document_analysis_service.create_run()` started superseding unfinished sibling runs automatically. Finds every `(document_id, scope)` group with more than one run, marks each non-newest run that never reached `reviewed` as `status='superseded'` and flips its still-open chunks (`pending`/`needs_reanalysis`/`split_requested`) to `skipped`, so they drop out of the "missing Obsidian notes" filter on `/list`. Runs whose chunks already carry Obsidian notes are reported but never touched; nothing is deleted (history stays browsable in `/chunks/:id`).

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/fix_duplicate_analysis_runs.py            # dry-run (default)
python imports/fix_duplicate_analysis_runs.py --apply    # write changes
python imports/fix_duplicate_analysis_runs.py --id 9245  # single document
```

### `review_publication_events.py`

One-off review of publications that were stored as world events: a sentence such as "w 2015 roku opublikowano badanie Towers i in." is a source of information, not an event (the timeline extractor now skips such statements, `timeline_events.is_publication_statement()`). Finds timeline entries (`document_events`) and registry events (`geo_events`) that only report a study or a book and moves them to information sources through `library/document_event_sources.py`: a timeline entry becomes an approved `cited` source of its document and leaves the timeline; a registry event becomes sources of the documents that cite it and is set to `rejected` (never revived by a repeated report) — only when nothing depends on it (still `proposed`, kind `other`, no participants, no assessment resting on it). Anything else is listed under SKIPPED with the reason, for a human. Dry-run executes nothing and rolls back.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/review_publication_events.py            # dry-run (default)
PYTHONPATH=. python -X utf8 imports/review_publication_events.py --apply
PYTHONPATH=. python -X utf8 imports/review_publication_events.py --limit 50
```

### `reattribute_facebook_facts.py`

One-off repair for Facebook-derived contact facts that were saved through `PATCH /contacts/<id>` after the sourced-fact layer landed: that endpoint records every value as a pinned `user_manual` assertion, so the values look like the owner's own input. Finds `user_manual` assertions of `birthday`/`gender`/`current_city`/`hometown` written by one `asserted_by` identity (`api-key:<id>` for the key the skill ran with — never a `user:<id>` from the web UI) since `--since`, re-labels them to `--source` (default `facebook`) and releases the manual pin via `contact_facts_service.reassign_assertion_source()`. The selected value and the Contact columns are untouched; only provenance changes, so later claims from better sources can compete normally.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/reattribute_facebook_facts.py --asserted-by api-key:63 --since 2026-09-28T14:45:00          # dry-run (default)
python imports/reattribute_facebook_facts.py --asserted-by api-key:63 --since 2026-09-28T14:45:00 --apply  # write changes
python imports/reattribute_facebook_facts.py ... --contact 586                                             # single contact
```

### `fix_place_tags.py`

One-off cleanup: merges duplicate `miejsce-*` tags created before `place_verification.py` started slugging tags from the geocoder's canonical spelling — inflected NER variants used to each get their own tag (`miejsce-kijowa` + `miejsce-kijow`). Recomputes each document's `miejsce-*` tags via `canonical_place_name()` on `geocode_cache.display_name` (no live geocoder calls) and rewrites `documents.tags`, dropping duplicates. Tags with no matching resolved place entity are left untouched. Run on the NAS DB 2026-07-11 (1 document updated).

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/fix_place_tags.py            # dry-run (default)
python imports/fix_place_tags.py --apply    # write changes
python imports/fix_place_tags.py --id 9216  # single document
```

### `strip_webpage_images_backfill.py`

One-off backfill: `library/article_cleaner.py`'s `clean_article_text()` has always replaced inline `![alt](url)` markdown images with `[imgN]` markers (persisting the URL to `document_images`), but only at import/re-analysis time — some `webpage`/`link` documents never went through it and still carried raw image markdown (including base64 `data:image/...` URIs) straight in `text_md`, feeding chunk analysis, the whole-document embedding fallback, and NER extraction with unnecessary noise. Uses `library.article_cleaner.extract_inline_images()` (the same regex/skip-pattern logic `clean_article_text()` uses internally, factored out for reuse) rather than the full cleanup pipeline, so this only ever touches images — never footers/links/portal-specific rules. Deliberately scoped to `document_type IN ('webpage', 'link')` only — **never** `obsidian_note` (images there matter) or `email` (article cleanup is never applied to emails). Run on the NAS DB 2026-09-11: 925 of 967 candidates updated, 13488 images moved into `document_images`; base64 documents dropped from 72 to 7, then (after fixing a bug where a junk placeholder deleted-with-no-alt never counted as an "extracted image" and so was skipped, and adding a targeted rule for broken `data:image` placeholders wrapped in a bracket-containing title — see `extract_inline_images()`) to 3. The remaining 3 (`link` docs about base64/CSS/JS themselves) are genuine code samples containing the literal string "data:image" — not `![...]()` markdown image syntax — correctly left untouched. Two of the fixed documents (audiopen.ai, an Instagram profile) had *only* a broken placeholder as their entire `text_md`; after cleanup they're empty — their content extraction had already failed, this just surfaced it.

**Data access: ORM (SQLAlchemy)** via `get_session()`, only when `--apply` is passed.

**Running:**
```bash
cd backend
python imports/strip_webpage_images_backfill.py                       # dry-run (default)
python imports/strip_webpage_images_backfill.py --apply
python imports/strip_webpage_images_backfill.py --id 10482
python imports/strip_webpage_images_backfill.py --apply --limit 20 --delay 0.5
python imports/strip_webpage_images_backfill.py --only-base64 --apply # the worst offenders first
```

**Arguments:**
- `--apply` — write to the database (default: dry-run only)
- `--id N` — process a single document by id (refuses if its `document_type` isn't `webpage`/`link`)
- `--limit N` — max number of documents to process
- `--only-base64` — restrict to documents with a `data:image` URI in `text_md`
- `--delay SECONDS` — sleep after each commit, to go easy on the NAS (default: 0.2)

### `backfill_webpage_text_from_md.py`

Fills the empty `text` of `webpage` documents from `text_md` (the same derivation as an editor save), for documents the `document_prepare` worker processed while it stored only Markdown. Writes only `text`; dry-run by default, `--apply` writes, `--id N` limits to one document.

### `rebuild_image_catalog_from_extracted.py`

One-off pilot: reconstructs missing URL-sourced `document_images` from the original raw markdown in `text_extracted`, using `library.article_cleaner.extract_inline_images()`. Discards the transformed text and never modifies `text_md` or `text_extracted`; no source HTML is fetched or re-extracted. Processes exactly one required document ID. Refuses missing documents, types other than `webpage`/`link`, empty snapshots, existing image rows with `storage_key IS NULL`, or any `document_analysis_runs`, `document_chunks`, or `document_embeddings` for that document. Analysis data requires a separate reviewed procedure. Refusal returns exit code `1`; a successful dry-run/write or a snapshot with no images returns `0`. Storage-backed image rows are left untouched.

**Data access: ORM (SQLAlchemy)** via `get_session()`. Reads in both modes; only `--apply` calls `replace_document_images()` and commits.

**Running:**
```bash
cd backend
python imports/rebuild_image_catalog_from_extracted.py --id 10482          # dry-run (default)
python imports/rebuild_image_catalog_from_extracted.py --id 10482 --apply  # write changes
```

**Arguments:**
- `--id N` — required document id (single-document pilot, no bulk mode)
- `--apply` — write to the database (default: dry-run only, reports image URLs/alts and counts)
- `-v` / `--verbose` — enable debug logging

### `strip_onet_google_promo_backfill.py`

One-off backfill: removes Onet's "Czytaj nas częściej w Google" promo block (the `[imgN: Logo]` marker plus the `Dodaj w Google [linkN]` button) from `text_md` of `webpage`/`link` documents imported before `article_cleaner.py` learned to drop it (`strip_onet_google_promo()` is the shared helper; the import path uses `_SKIP_IMAGE_URL_PATTERNS` and `_clean_lines_onet`). Also deletes the URL-sourced `Logo_desktop_Onet.svg` row from `document_images`. Documents with embeddings or analysis runs are reported and skipped unless `--include-analyzed` (then only `text_md` and the logo row change; existing chunks/embeddings keep the old text).

**Data access: ORM (SQLAlchemy)** via `get_session()`, writes only with `--apply`.

**Running:**
```bash
cd backend
python imports/strip_onet_google_promo_backfill.py                              # dry-run (default)
python imports/strip_onet_google_promo_backfill.py --apply
python imports/strip_onet_google_promo_backfill.py --apply --include-analyzed --id 10752
```

### `backfill_person_wikipedia_url.py`

Fills `persons.wikipedia_url` from the Wikidata sitelinks (Polish Wikipedia first, English as fallback) for persons that have a `wikidata_qid` and no address yet; a hand-entered address is never overwritten. Asks Wikidata for 50 ids per request and pauses between batches, so run it in small portions (`--limit`). Dry-run by default.

**Data access: ORM (SQLAlchemy)** via `get_session()`, writes only with `--apply`.

```bash
cd backend
python imports/backfill_person_wikipedia_url.py                    # dry-run (default)
python imports/backfill_person_wikipedia_url.py --apply --limit 200
```

### `backfill_person_life_dates.py`

Fills empty `persons.birth_date` / `death_date` from Wikidata for persons with a `wikidata_qid` (hand-entered dates are never overwritten; a later run also picks up newly recorded deaths). Dry-run by default, 50 ids per request with a pause; `--limit` / `--after-id` for portions.

```bash
cd backend
python imports/backfill_person_life_dates.py
python imports/backfill_person_life_dates.py --apply --limit 200
```

### `organization_descriptions_backfill.py`

One-off backfill for `Organization.description` (global organization registry, `library/db/models.py`) — shown as a tooltip and ℹ️ marker on organization chips in the reader (`EntitiesPanel.tsx`/`read.tsx`, `GET /website_entities`'s `organization_description` field). For each organization missing a description, asks the tagging LLM (`TAGGING_MODEL` config, default Bielik) for one short Polish sentence; skips (never guesses) an organization the model answers "NIEZNANA" for, so an ambiguous/obscure name doesn't get a wrong tooltip shown to every future reader. New organizations resolved after this backfill (or edited by a human) can also get their `description` set directly via `PATCH /organizations/<id>` from the reader's "Edytuj" mode.

**Data access: ORM (SQLAlchemy)** via `get_session()`, only when `--apply` is passed. LLM calls happen in both dry-run and `--apply` (there's no other way to preview the description).

**Running:**
```bash
cd backend
python imports/organization_descriptions_backfill.py            # dry-run (default)
python imports/organization_descriptions_backfill.py --apply
python imports/organization_descriptions_backfill.py --apply --limit 20
python imports/organization_descriptions_backfill.py --apply --id 534
```

**Arguments:**
- `--apply` — write to the database (default: dry-run only, prints what each organization would get)
- `--id N` — process a single organization by id
- `--limit N` — max number of organizations to process

### `organization_types_backfill.py`

One-off: assigns a dictionary type (`organization_types`) to organizations that have none. The model gets the name, aliases, short description (and up to two document titles, only for the in-house model) and a closed list of codes plus `none`; only `confidence == "high"` with a real code is written, never `country`, never over an existing type. A CSV report (`--report`) lists every decision, so a run can be undone from it. Measured on a 36-organization sample (2026-12-02): Bielik was wrong on about a quarter of its "high" answers (a city as a formation, a river as an institution), `openrouter/anthropic/claude-sonnet-5.5` made none of those mistakes — use it for this (`--model`); it sends names only, so no private document title leaves the machine. Run on the NAS 2026-12-02: 603 of 1786 typed, the rest are NER leftovers or unknown names and stay for a human.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/organization_types_backfill.py --limit 36 --model openrouter/anthropic/claude-sonnet-5.5   # dry-run
PYTHONPATH=. python -X utf8 imports/organization_types_backfill.py --apply --model openrouter/anthropic/claude-sonnet-5.5
```

### `backfill_obsidian_content_groups.py`

One-off backfill for the content-group (Tematy) auto-classification hook added to `obsidian_reimport_service.py` — that hook only fires for notes created/updated after it shipped, so already-imported `obsidian_note` documents (e.g. #9922 "jq", tagged `linux` but with no "Linux" content group membership) need a retroactive pass. Enqueues a `content_group_suggest` job per document via `content_group_suggestion_service.request_suggestions()` — **does not call the LLM itself**; classification (and, above `CONTENT_GROUP_AUTO_APPLY_MIN_CONFIDENCE`, auto-assignment into `content_groups`) happens asynchronously via the worker already running on the NAS. By default only documents with zero existing group memberships are enqueued (`--force` to include already-classified ones too).

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/backfill_obsidian_content_groups.py                    # dry-run (default)
python imports/backfill_obsidian_content_groups.py --apply
python imports/backfill_obsidian_content_groups.py --apply --id 9922  # single document
python imports/backfill_obsidian_content_groups.py --apply --limit 20
```

**Arguments:**
- `--apply` — enqueue jobs (default: dry-run, lists candidates only)
- `--id N` — process a single document by id
- `--limit N` — max number of documents to process
- `--force` — also re-enqueue documents that already have a content group membership

### `fix_ambiguous_institution_orgs.py`

One-off registry repair (NAS, 2026-11-05) for the bare institution names "Kongres" and "Senat": folds the lemma-named duplicates of the US Congress (#44, #54, #1370) into #55 and renames it "Kongres Stanów Zjednoczonych", moves the two Polish "Senat" documents (#9360, #11178) from #46 to a new "Senat Rzeczypospolitej Polskiej" and renames #46 "Senat Stanów Zjednoczonych" (and #1083 "Indyjski Kongres Narodowy"), then replaces the bare inflected forms among the GLOBAL aliases with `organization_ambiguous_aliases` rows carrying a context hint, so `entity_service` settles each mention per document (see "Ambiguous institution names" in `library/CLAUDE.md`). It goes through `merge_organizations()` / `rename_organization()` (information sources and entity chips stay in step), refuses to run when an organization no longer has the name it expects, and is idempotent. **Deploy the code first**: with the old code a curated ambiguous alias without the global alias would create a new lemma-named organization when the model answers `NONE`.

**Data access: ORM (SQLAlchemy)** via `get_session()`; dry-run (default) executes everything and rolls back.

```bash
cd backend
python -X utf8 imports/fix_ambiguous_institution_orgs.py            # dry-run (default)
python -X utf8 imports/fix_ambiguous_institution_orgs.py --apply
```

### `fix_country_institution_orgs.py`

Registry repair for institutions shared by many countries (`library/country_institutions.py`): renames organizations such as "Ministerstwo Obrony Rosji" to "Ministerstwo Obrony (Rosja)", merges duplicates of the same pair, and moves country-bearing aliases off bare organizations. Documents linked to a bare organization ("MSZ") are left for a NER refresh. Goes through `rename_organization()` / `merge_organizations()`, idempotent; dry-run (default) executes everything and rolls back.

```bash
cd backend
python -X utf8 imports/fix_country_institution_orgs.py            # dry-run (default)
python -X utf8 imports/fix_country_institution_orgs.py --apply
```

### `create_country_organizations.py`

Creates or promotes one registry organization per country of `library/country_gazetteer.py` (`organization_type='country'`, a `based_in` tie to the `kraj-<slug>`, `primary_note_document_id` pointing at the imported `…/Kraje/…/<Country>.md` note when exactly one file name matches — case- and diacritic-insensitive). An existing organization is promoted only when its canonical name matches; a match through an alias alone (an NER lemma such as "Male" with alias "Mali"), another organization type or several candidates are reported as `CONFLICT` and left untouched for a human to rename/merge first. No aliases are generated and `description` stays empty (the note holds the text). Planning is pure (`library/country_organizations.py`, tests: `tests/unit/test_country_organizations.py`); the report lists countries whose note is missing or ambiguous.

**Data access: ORM (SQLAlchemy)** via `get_session()`, writes only with `--apply`.

```bash
cd backend
python imports/create_country_organizations.py            # dry-run (default): counts + PROMOTE / CONFLICT / NOTE lines
python imports/create_country_organizations.py --apply
```

- `evaluate_common_word_media.py` — read-only common-word media evaluation on labelled real/invented fixture cases; `--model`, `--repeat`; per-case verdicts and accuracy (model calls may record usage).

### `evaluate_person_context.py`

Runs the real one-word person classifier (`library/person_context_classifier.py`, Bielik via `NER_CONTEXT_MODEL`) on `tests/fixtures/person_context_cases.json` — real contexts of doc #11274, each case labelled `person` / `not_person` — and prints, per run, the real persons it would wrongly drop (`harmful`) and the non-persons it would keep (`missed`). `--shuffle --repeat N` changes the batch composition every run (a verdict depends on the neighbours), `--single-pass` skips the confirming second pass, `--prompt-file F` swaps the system prompt and identifies it by a content hash, `--model M` the model, `--verbose` prints the rationale of every wrong verdict. Makes paid LLM calls (usage rows with no document id); no database writes otherwise.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/evaluate_person_context.py --shuffle --repeat 4 --verbose
```

### `evaluate_place_context.py`

Replays the captured candidate batches in `tests/fixtures/place_context_cases.json` through the production place context classifier. Omitting `--model` scores the stored baseline offline. Repeat `--model` to compare models on the same candidate contexts, order and batch composition. Live comparisons use the built-in template snapshot. The JSON report gives per-case verdicts, prompt versions, confidence and missing responses. The fixture records the original provider, model ID, usage log ID and system prompt hash. Cases without `expected` preserve the original batch composition and are excluded from scoring. Live calls may incur charges and record usage without a document ID.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/evaluate_place_context.py --model Bielik-11B-v3.2-Instruct --model openrouter/google/gemma-4-31b-it
```

### `narrative_trial.py`

Read-only trial of narrative detection (`library/narrative_service.py`): picks public `webpage` documents (explicit `--ids`, newest Russia/Ukraine-related pages, random unrelated controls), scores each against a narrative set seed (`--seed`, default `data/narratives/ru_viedm_2026_10.json`) through Fabryka Basal and writes a JSON report (`--out`). Never writes to the database and never selects private document types (the free Fabryka tier may retain content). ~4 Fabryka calls per 1800-char piece, `--max-pieces` (default 4) pieces per document.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/narrative_trial.py --out tmp/narr_trial.json --related 20 --control 6 --ids 10774
```

### `tools_import_from_notes.py`

Fills the tool catalog (`tools`) from the Obsidian "application description" notes: Purpose, Type of application, Licence, homepage / GitHub / Wikipedia / pricing links, Pricing type, **Works on**, Key Points, Important Commands and Additional Notes (parsed by `library/tool_note_parser.py`, template placeholders ignored). Only still-empty fields are filled (`--overwrite` replaces existing ones). A tool without `obsidian_note_path` is matched to a vault note by file name (`jq` → `jq.md`, `Trivy` → `Trivy - Security scan….md`); an ambiguous or missing match is reported and skipped, a matched path is saved. Reads the vault from `--vault` (default `OBSIDIAN_VAULT_PATH` or the local vault). The NAS equivalent for one tool is `POST /tools/<id>/import_note` (the "Wczytaj z notatki" button on `/tools`).

**Data access: ORM (SQLAlchemy)** via `get_session()`, writes only with `--apply`.

```bash
cd backend
python -X utf8 imports/tools_import_from_notes.py            # dry-run (default): one line per tool
python -X utf8 imports/tools_import_from_notes.py --apply
python -X utf8 imports/tools_import_from_notes.py --id 52 --apply
```

### `public_people_import.py`

Imports the vault notes about public people (`02-wiedza/people i firmy/public/**`) into the person registry as `kind='public'` persons (not contacts): description from the first prose line, links from the note's URLs (labelled by their text or host), the note path, aliases (a nickname in "Claudowski - Tomasz Cholewa"), and links to knowledge sources — `[[wikilinks]]` to courses and the sources named in an `--overrides` JSON (e.g. a channel the person hosts). Fills only empty fields; an existing registry person is promoted to public. File names the script cannot read as a person ("talkpython", surname-first "Górczyk Przemek") are listed and skipped until an override gives the name. See the script's docstring for the overrides format.

**Data access: ORM (SQLAlchemy)** via `get_session()`, writes only with `--apply`.

```bash
cd backend
python -X utf8 imports/public_people_import.py --overrides ../tmp/people.json            # dry-run (default)
python -X utf8 imports/public_people_import.py --overrides ../tmp/people.json --apply
```

### `youtube_batch_analyze.py`

Bielik LLM chunk analysis of an **existing** document (by `--doc_id`): chunk splitting, speaker extraction/labeling, two-pass rewrite + summarize, topic grouping, synthesis, DB persistence. Moved from `test_code/` — the pipeline lives in `library/document_analysis_service.py` + `library/chunk_llm_analysis.py` (shared with Flask `chunk_review_routes.py`); file exports in `library/analysis_exports.py`. For a brand-new video, use `youtube_add.py <URL> --analyze` instead.

**Data access: ORM (SQLAlchemy)** via `DocumentAnalysisService.create_run()`; writes `document_analysis_runs` / `document_chunks` / `document_topic_sections` and exports MD/JSON/debug/HTML (with YouTube timestamp links) to `.claude/exports/`.

**Running:**
```bash
cd backend
python imports/youtube_batch_analyze.py --doc_id 9158
python imports/youtube_batch_analyze.py --doc_id 9158 --dry_run          # chunk breakdown + cost estimate, no API calls
python imports/youtube_batch_analyze.py --doc_id 9158 --no_synthesis
python imports/youtube_batch_analyze.py --doc_id 9158 --speaker1 "..." --speaker2 "..."
```

**Arguments:**
- `--doc_id N` — document ID in the database (required)
- `--model NAME` — LLM model (default: `Bielik-11B-v3.0-Instruct`; also `arklabs/...` variant)
- `--chunk_size N` — characters per chunk (default: 5000 ≈ 1500 tokens)
- `--speaker1 NAME` / `--speaker2 NAME` — explicit speaker names (skips LLM speaker extraction)
- `--no_synthesis` — skip the final synthesis step
- `--dry_run` — preview chunk breakdown and cost estimate without calling the API

**Prerequisites:**
- `.env` with `POSTGRESQL_*` variables and `CLOUDFERRO_SHERLOCK_KEY`
- Cost: ~0.05 EUR per 90K-char transcript at 0.56 EUR/M tokens

### `freedom_house_import.py`

Standalone query tool for Freedom House "Freedom in the World" country ratings, fetched from the Our World in Data API. **Does not touch the Lenie database** — data is cached as CSV in `{CACHE_DIR}/freedom_house.csv` (default `backend/tmp/`). Supports Polish and English country names (built-in mapping) and generates ready-to-paste markdown blocks for Obsidian country notes.

**Running:**
```bash
cd backend
python imports/freedom_house_import.py --download                 # fetch/update the CSV cache (run first)
python imports/freedom_house_import.py --country "Korea Północna" # latest data, PL or EN name
python imports/freedom_house_import.py --country Poland --history # all years
python imports/freedom_house_import.py --list --status "Not Free"
python imports/freedom_house_import.py --markdown "Iran"          # markdown block for Obsidian
```

### `control_questions.py`

Standalone helper that filters "control questions" (geopolitical analysis prompts) from a markdown file in the Obsidian vault by thematic tags. **Does not touch the Lenie database.** Used when writing country/region notes to pull only the relevant question sections.

**Running:**
```bash
python imports/control_questions.py --list-tags
python imports/control_questions.py --tags wojsko,gospodarka,sojusze
python imports/control_questions.py --tags geopolityka --file path/to/questions.md
```

The default questions file path is currently hardcoded (Obsidian vault) — see backlog for moving it to config.

### `import_control_questions.py`

Seeds the `control_questions` table from Obsidian markdown using `parse_sections()` and the shared
`library/control_question_tags.py` mapping. The question bank is managed in the database via
`/control-questions`. Dry-run mode avoids database access. `--apply` skips existing categories and
`--apply --replace` explicitly replaces the categories present in the input.

**Data access: ORM (SQLAlchemy)** via `get_session()`, only when `--apply` is passed.

**Running:**
```bash
cd backend
python imports/import_control_questions.py               # dry-run preview, all .md files in the default vault dir
python imports/import_control_questions.py --apply
python imports/import_control_questions.py --dir "C:\...\_pytania_kontrolne" --apply
```

### `select_control_questions.py`

Cheap-LLM (Bielik) router: for one document, selects which control questions (from `control_questions`, filtered
to the document's tags) are actually answered by its content, and stores the answers in
`document_control_answers` (`library/control_question_selection.py`, replace semantics, per reader chapter for
books) with the `control_question_selection` prompt version. Zero LLM calls when the document has no tag matching any active question. Also runs automatically as
part of `library/document_enrichment.py`'s per-document enrichment stage — this CLI is for manual/local runs
(dry-run preview, single-chapter reruns). The `/lenie-obsidian-note` skill's on-demand trigger goes through
`POST /document/<id>/select_control_questions` instead (same `refresh_document_control_answers()` under the
hood) so it doesn't need direct ORM/DB access from the caller's machine.

**Data access: ORM (SQLAlchemy)** via `get_session()`.

**Running:**
```bash
cd backend
python imports/select_control_questions.py --id 9204 --dry-run     # preview, no DB writes
python imports/select_control_questions.py --id 9204                # classify + store
python imports/select_control_questions.py --id 9204 --chapter 37   # re-run one book chapter
```

### `migrate_data_to_cache.py`

One-time migration script: copies UUID-named `.html`/`.txt` files from `imports/data/` (legacy S3 download location) into the `{CACHE_DIR}/markdown/{doc_id}/{doc_id}.ext` convention used by `document_prepare.py`. Looks up `doc_id` by `uuid` in PostgreSQL. Files are **copied**, not moved — use `--delete-source` to remove originals after a successful copy. Supports `--dry-run`, `--source-dir`, `--target-dir`.

### `detect_faces.py`

Standalone tool: detects faces in an image and prints pixel bounding boxes as JSON. **Does not touch the Lenie database.** Uses OpenCV's Haar cascade (`library/face_detection.py`, optional dependency — `uv sync --extra imaging`, pinned `opencv-python-headless>=4.9,<5` since 5.0 dropped the bundled Haar cascade data and the `CascadeClassifier` API entirely, verified 2026-09-13). Used by the `/lenie-contact-photo-split` skill (`.agents/skills/lenie-contact-photo-split/SKILL.md`) to get precise crop boundaries when splitting a multi-person contact photo, instead of eyeballing coordinates — a two-adult photo detects both faces reliably; a busier family photo with small/turned/blurred children's faces may miss one, which is fine since the skill already asks the user before creating contacts for children rather than assuming.

**Running:**
```bash
cd backend
uv sync --extra imaging                              # once, installs opencv-python-headless
python imports/detect_faces.py path/to/photo.png
python imports/detect_faces.py path/to/photo.png --min-size 60   # raise the minimum face box side (default 40px)
```

### Private contact book imports (`contacts` table, `library/contact_routes.py`)

These write to the private contact book (personal CRM), independent of the NER persons registry.

- **`google_contacts_import.py`** — import of a Google Contacts CSV export into `contacts`. Strips a hand-appended name suffix (`--suffix-text`, default "Tuwima Gardens") into a `contact_groups` membership named `--suffix-group` (default "Tuwima Gardens Mieszkańcy"; unified with the same label already in the CSV's Labels column) — the suffix match isn't anchored to end-of-string, so extra trailing text (e.g. "- Filip gr 4 mama Hugo") keeps its hint rather than losing it. Maps other Labels to groups (dropping Google's own `* myContacts`/`* starred` bookkeeping), matches existing contacts by normalized name to avoid duplicates. Re-run per CSV export with a different group: `python imports/google_contacts_import.py --csv "../tmp/contacts.csv" [--apply]` (Tuwima Gardens defaults), or `python imports/google_contacts_import.py --csv "../tmp/contacts_filip.csv" --suffix-text "Filip gr 4" --suffix-group "Przedszkole - Filip gr. 4" [--apply]` (any other one-off group).
- **`court_case_contacts_import.py`** — one-off: matches/imports a KRZ (Krajowy Rejestr Zadłużników) court-case creditor CSV against the contact book, storing PESEL/derived birthday and case notes; optional `--contacts-csv` phone backfill from the same Google export.
- **`backfill_krz_tuwima_group.py`** — one-off: adds every KRZ-creditor contact (identified by the "Sprawa Tuwima Gardens (KRZ)" notes marker) to the "Tuwima Gardens Mieszkańcy" `contact_groups` row — covers creditors that `google_contacts_import.py`'s name match missed.
- **`whatsapp_neighbor_profiles.py`** — builds/updates a structured social-memory-aid profile (occupation, hobbies, pets, recent events, small-talk suggestions — accessibility use case) on `Contact.whatsapp_profile` (JSONB) from a WhatsApp "Export chat" `.txt` file, one LLM-merged profile per sender across chunked history, re-runnable incrementally (per-group watermark stored in `whatsapp_profile.groups`). Matches an existing contact by phone number (reliable) then by normalized name (only when unambiguous — see `feedback_no_merge_unverifiable_contacts.md`), else creates a new one; assigns the resolved `--contact-group` (default "Tuwima Gardens Mieszkańcy"). Optional `--contacts-csv`/`--contacts-suffix` resolve a phone-only WhatsApp sender to a real name, `--owners-csv` matches an apartment. `python imports/whatsapp_neighbor_profiles.py --export "chat.txt" [--apply]`. Superseded an earlier Document-based version (one synthetic `whatsapp://...` Document per neighbor) — that duplicated the place a person's info had to be looked up in.
- **`whatsapp_neighbor_profiles_migrate_to_contacts.py`** — one-off: migrated the 97 pre-existing Document-based neighbor profiles onto `Contact.whatsapp_profile` and deleted the Documents (2026-08-24). Kept for reference/re-use if another Document-based batch ever needs the same treatment.
- **`fix_filip_gr4_false_name_matches.py`** — one-off correction: `google_contacts_import.py`'s pre-fix weak-key name matching had merged 4 bare-first-name rows ("Aneta", "Edyta", "Magdalena", "Tomasz") from the Filip gr4 CSV onto unrelated pre-existing contacts sharing that first name from an earlier, unrelated import — different phone numbers confirmed they're different people. Removes the wrongly-added "Przedszkole - Filip gr. 4" membership from the 4 existing contacts and creates 4 new ones with the CSV's own phone numbers instead. Hardcodes the specific contact IDs/names involved — not a general-purpose tool, kept for the audit trail.
- **`backfill_filip_gr4_contact_photos.py`** — one-off: uploads profile photos for "Przedszkole - Filip gr. 4" members from a local directory of image files named `"<bare name>.<ext>"` or `"<bare name> - Filip gr 4.<ext>"` (same convention `google_contacts_import.py` strips), matched case-insensitively against the group's contacts. Uses the same storage path as `POST /contacts/<id>/photo` (`ObjectStorage.put_bytes()` under `contacts/<uuid>/photo<ext>`) — **run it where `library.storage.storage_from_config()` resolves to the real backend storage** (inside the `lenie-ai-server` container on the NAS, or with `STORAGE_BACKEND=minio` + matching credentials exported locally), not from a bare dev-machine shell, which silently defaults to `LocalStorage` under `/app/data` on whatever machine ran it and writes a `photo_storage_key` the real backend can never read. `python imports/backfill_filip_gr4_contact_photos.py --dir "../tmp/filip-gr-4" [--apply]`.

### Full WhatsApp chat log import (`chat_conversations`/`chat_messages` tables)

- **`whatsapp_chat_import.py`** — imports the raw message-for-message log of a WhatsApp export (every participant, not just the account owner) plus attachments, into `chat_conversations`/`chat_messages`. Deliberately separate from `whatsapp_neighbor_profiles.py` above: that script reads the same export format but writes only LLM-distilled facts onto `Contact.whatsapp_profile` and never stores raw text; this one stores the full archive and never calls an LLM. Both can run against the same export independently. Accepts either WhatsApp's media-included export (a `.zip` containing one `.txt` plus every attachment, auto-detected by file signature) or a text-only `.txt` (no attachment bytes available, only filenames get recorded). `--chat-key` is a stable id chosen once per conversation (kept the same across repeat exports of the same group — WhatsApp reuses a display name across "Czat ogólny", "Czat ogólny (1)", ...); re-running against a newer export of the same chat only inserts messages not already present, both via a `last_imported_at` watermark (skip-ahead optimization) and a `dedup_hash` unique constraint (WhatsApp exports carry no stable per-message id, so identity is `sha256(chat_key|sender_name_raw|sent_at|content-or-attachment-filename)`) — safe to re-run on every fresh export. `contact_id` is resolve-only (`library.whatsapp_parser.find_contact` — phone then normalized name against the existing contact book) and never creates a new `Contact`, unlike `whatsapp_neighbor_profiles.py`, since a full multi-participant log seeing an unfamiliar name isn't a reason to add them to the private contact book. `--sender-suffix` (default "Tuwima Gardens", same convention `google_contacts_import.py` strips) is cut off the sender's display name (`library.whatsapp_parser.strip_sender_suffix`) *before* that name match — WhatsApp's own export carries this trailing " - <suffix>" tag but the contact book never does, so without stripping it the normalized-name key never matches (found 2026-09-21: ~130 senders on the "Tuwima Gardens" chat had a real, unambiguous matching contact but `contact_id` stayed `NULL`; backfilled for already-imported rows via `whatsapp_chat_backfill_contacts.py` below). Attachments are uploaded via `library/storage.py`'s `ObjectStorage` (same abstraction as `document_images`/`contact_photos`) under `chat_media/<chat_key>/<sha256-of-bytes>_<original filename>`; some attachments are excluded from the export by WhatsApp itself (its own per-file/total export size limit) and show up as a bare "media pominięte" line with only a filename, no bytes — recorded with `media_original_filename` set but `media_storage_key` left `NULL`. **Privacy**: stores every participant's actual message text, so only point it at chats the account owner has the right to archive in full (e.g. a group they're a member of). Parsing/attachment-detection/sender-resolution helpers are shared with `whatsapp_neighbor_profiles.py` via `library/whatsapp_parser.py` — a parser fix only needs to happen once.
  ```
  cd backend
  python imports/whatsapp_chat_import.py --export "chat.zip" --chat-key "tuwima-gardens/czat-ogolny" --chat-name "Tuwima Gardens - Czat ogólny"   # dry-run: stats only
  python imports/whatsapp_chat_import.py --export "chat.zip" --chat-key "..." --chat-name "..." --apply
  python imports/whatsapp_chat_import.py --export "chat.zip" --chat-key "..." --chat-name "..." --apply --skip-media   # text log only, no MinIO uploads
  python imports/whatsapp_chat_import.py --export "chat.zip" --chat-key "..." --chat-name "..." --apply --limit 50 -v # smoke test
  ```
  Live sync (`library/whatsapp_sync_service.py`) now covers the same tables without manual exports; the importer skips a text message that has an unambiguous synced twin (same text, same minute, exactly one match) so importing an export after sync does not double it.
  Known limitation: a message first imported with `--skip-media` won't retroactively get its attachment uploaded on a later re-import (its `dedup_hash` is unchanged, so it's treated as already-imported) — delete that row first if a media backfill is needed.
- **`whatsapp_chat_backfill_contacts.py`** — one-off: re-resolves `contact_id` for already-imported `chat_messages` rows left `NULL` before `whatsapp_chat_import.py` stripped the sender's community-name suffix — re-running the importer itself won't fix these, since `dedup_hash` for an already-present message is unchanged and the row is skipped as a duplicate rather than updated. Only touches rows with `contact_id IS NULL`; uses the same resolve-only `find_contact()` (ambiguous same-name contacts stay unresolved, matching the importer's own safety rule).
  ```
  cd backend
  python imports/whatsapp_chat_backfill_contacts.py --chat-key "tuwima-gardens/czat-ogolny"          # dry-run
  python imports/whatsapp_chat_backfill_contacts.py --chat-key "tuwima-gardens/czat-ogolny" --apply
  python imports/whatsapp_chat_backfill_contacts.py --chat-key "..." --sender-suffix "Inna Grupa" --apply
  ```
- **`whatsapp_chat_media_local_backfill.py`** — one-off fix script: re-uploads chat_messages media that landed on the wrong storage backend (e.g. a dev-machine shell run with `SECRETS_BACKEND=env` bypasses Vault, where `STORAGE_BACKEND`/MinIO credentials actually live, so `storage_from_config()` silently falls back to `LocalStorage` — see `feedback_dev_machine_storage_backend_mismatch.md`) back to the real one, under the same already-recorded key (keys are backend-independent, so no DB changes are needed — only the bytes need to move). **Must run where `storage_from_config()` resolves to the real backend** — copy the misplaced local directory plus this script into the `lenie-ai-server` container via `docker cp` and run it there (`SECRETS_BACKEND=vault` by default in the container), not from a bare dev-machine shell. `python imports/whatsapp_chat_media_local_backfill.py --dir /tmp/chat_media_backfill --key-prefix chat_media [--apply]`. Kept for reference/re-use if the same class of mistake happens again.

## Search quality and embedding index (read-only)

- `evaluate_search_quality.py` — hit@1, recall@5/10, MRR@10 and the share of short fragments in the top 20 for
  `tests/fixtures/search_quality_queries.json`, semantic leg and `SearchService` hybrid separately. `--index-version N`
  measures the rows of one version; `--sample` compares stored version 1 with version 2 built in memory, ranking the
  expected documents only; `--cache FILE` avoids paying for the same vectors twice; `--max-tokens` caps the cost.
  Embeddings are paid and not recorded in `llm_usage_logs`. Stored baseline: `docs/search-quality-baseline.json`.
- `embedding_index_dry_run.py` — fragments, lengths, tokens and cost of building version 2 for the whole corpus.
  No model calls.

Both open the database with `default_transaction_read_only=on` and work before and after the `index_version`
migration.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/evaluate_search_quality.py --cache /tmp/vectors.json
PYTHONPATH=. python -X utf8 imports/embedding_index_dry_run.py
```

## Running scripts against the NAS production DB (from a dev machine)

The NAS PostgreSQL is exposed at **`192.168.200.7:5434`**, database name
**`lenie-ai`** (created by `01-create-database.sql`, see
`docs/CICD/NAS_Deployment.md`), user `postgres`. The password is the compose
default `postgres` unless `NAS_DB_PASSWORD` overrides it on the NAS.

The repo-root `.env` sets `SECRETS_BACKEND=vault`, which is NOT automatically
what these scripts use from a dev shell. To target the NAS deterministically,
override via the env backend:

```powershell
cd backend
$env:PYTHONPATH='.'; $env:SECRETS_BACKEND='env'
$env:POSTGRESQL_HOST='192.168.200.7'; $env:POSTGRESQL_PORT='5434'
$env:POSTGRESQL_DATABASE='lenie-ai'; $env:POSTGRESQL_USER='postgres'
$env:POSTGRESQL_PASSWORD='postgres'
python -X utf8 imports/<script>.py          # dry-run first, then --apply
```

Every DB-writing script here defaults to dry-run — read its docstring before
reaching for `--apply`.

## Architecture Notes

- All scripts bypass the REST API intentionally — they are meant for local or scheduled operations, not the web interface.
- DB-writing scripts use ORM models (`Document` from `library.db.models`) with `get_session()` from `library.db.engine`. Session lifecycle: `session = get_session()` → `try` → `session.commit()` → `finally` → `session.close()`.
- Document creation goes through `DocumentService.import_document(skip_if_exists=True)` (`library/document_service.py`), which handles duplicate detection via `Document.get_by_url()`.
- Bulk import runs from the remaining CLI tools are recorded in the `import_logs` table via `ImportLogTracker` (`library/import_log_tracker.py`). `dynamodb_sync.py` uses the latest successful run's UTC `started_at` as its exact automatic watermark. Legacy `since_date`/`until_date` remain day-level reporting fields; the exact UTC watermark and selected timezone are stored in `parameters`.
- `control_questions.py` and `freedom_house_import.py` are standalone tools that never touch the database.

- `relation_extraction_eval.py` — compares relation models/runs using GET-only REST inputs or local JSON and optional gold; writes JSON and Markdown only outside Git repositories. Only `ai_ask` usage logging persists to the DB. See `docs/relation-extraction-model-comparison.md`.
  JSON results and Markdown summaries include the active extraction and verification versions used by each run.

- `evaluate_org_person.py` — real-model, two-pass org-to-person evaluation on `tests/fixtures/org_person_cases.json`; default `NER_ORG_PERSON_MODEL` / `openrouter/google/gemma-4-31b-it`; `--model`, `--repeat`, `--verbose`; any non-person conversion is harmful, unconverted persons are missed. Uses labelled public contexts; production additionally gates document type and OpenRouter availability.

- `compare_org_person_models.py` — from `backend/`: `PYTHONPATH=. .venv/Scripts/python.exe imports/compare_org_person_models.py --export --documents 11316 11299 --out C:/lenie-eval/org-person.json --base-url http://192.168.200.7:5055` (GET only, `LENIE_API_KEY`); compare: `PYTHONPATH=. .venv/Scripts/python.exe imports/compare_org_person_models.py --dataset C:/lenie-eval/org-person.json --models openrouter/google/gemma-4-31b-it decision:typesafe/jev-1.13 --out-dir C:/lenie-eval/org-person-results --labels tests/fixtures/org_person_real_labels.json --thresholds 0 0.6 0.9 0.95` (optional `--prompt-file F`). All output paths must be outside any Git repository; reports omit contexts and count (document, name) occurrences.

Both organization-to-person evaluators use the versioned built-in chat prompt by default. A system prompt
supplied with `--prompt-file` is used literally and receives a content-derived label. The comparison JSON
records the chat verdict and confirmation labels per occurrence. Typed comparisons leave those labels unknown.

## `detect_version_conflicts.py` (prototype)

Read-only: finds two versions of who is responsible for one act, communication techniques (closed list, verbatim
quotes) and, by code from Wikidata P570, a blamed person who was already dead on the publication date. Sends the
text of public documents to the chosen model (`--model`, repeatable) using the active PR analysis template.
Each result includes its prompt label. The CLI works with read-only database access.
Input: document ids (`GET /website_get`, `LENIE_API_KEY`) or `--file` with a saved document JSON.
Tried on 2026-12-22 on six articles: `openrouter/anthropic/claude-sonnet-5.5` gave usable results;
`Bielik-11B-v3.2-Instruct` repeated conflicts and tagged explicit denials as `no_denial`. No labelled set yet.

```bash
cd backend
PYTHONPATH=. python -X utf8 imports/detect_version_conflicts.py 11355 --model openrouter/anthropic/claude-sonnet-5.5
```

### Import prompt provenance

Organization backfills retain independent provenance for descriptions and types. Recipe photo reports
sign each model mapping against the selected book and page. Applying a reviewed mapping preserves
the label only when the mapped values match the proposal. The footnote importer records successfully
applied marker decisions on the cleaned document. The narrative trial records the seed slug and digest,
decision template labels and the producing label for each score.
