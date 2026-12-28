# Embeddings — Database Design

This document describes how vector embeddings are stored and queried in Project Lenie's PostgreSQL database.

## Overview

Embeddings are numerical vector representations of text, used for semantic similarity search. When a user searches for similar documents, the system converts the query text into a vector and finds documents whose vectors are closest (cosine similarity).

## Database Schema

Embeddings are stored in the `public.document_embeddings` table:

| Column | Type | Description |
|--------|------|-------------|
| `id` | `serial PK` | Auto-incrementing primary key |
| `document_id` | `integer NOT NULL` | FK → `documents.id` (CASCADE delete) |
| `chunk_id` | `integer` (nullable FK → `document_chunks.id`, ON DELETE SET NULL) | Chunk the embedding was generated from; NULL for non-chunk embeddings (e.g. title+summary link embeddings). Added by `init/16-add-chunk-id-to-embeddings.sql` |
| `language` | `varchar(10)` | Language of the embedded text. (Column was originally created with the typo `langauge`; renamed to `language` by `init/08-fix-language-typo.sql`) |
| `text` | `text` | Source-language text that was embedded |
| `text_original` | `text` | Source text retained for compatibility and display |
| `embedding` | `halfvec` | The vector embedding (16-bit floats) — dimensionless, supports any model |
| `model` | `varchar(100) NOT NULL` | Name of the embedding model used |
| `index_version` | `smallint NOT NULL DEFAULT 1` | Splitter that produced the row; see "Index versions" below |
| `created_at` | `timestamp DEFAULT CURRENT_TIMESTAMP` | When the embedding row was created. (The 11g rename `created_at → ingested_at` was applied only to the `documents` table — other tables keep their own `created_at`) |

Schema file: [`backend/database/init/04-create-table.sql`](../backend/database/init/04-create-table.sql)

## Multi-Model Support

The `embedding` column uses pgvector's dimensionless `halfvec` type (16-bit floats, no fixed dimension). This allows storing embeddings from different models with different vector sizes in the same table.

### Supported Models

| Model | Provider | Dimensions | Multilingual | Status | Cost (per 1M tokens) | Documentation |
|-------|----------|-----------|--------------|---------------------|---------------------|---------------|
| `text-embedding-ada-002` | OpenAI | 1536 | Limited/legacy | Legacy compatibility | $0.10 | [OpenAI Embeddings](https://platform.openai.com/docs/models/text-embedding-ada-002) |
| `amazon.titan-embed-text-v1` | AWS Bedrock | 1536 | Limited | No | $0.10 | [Titan Text Embeddings](https://docs.aws.amazon.com/bedrock/latest/userguide/titan-embedding-models.html) |
| `amazon.titan-embed-text-v2:0` | AWS Bedrock | 1024 | Yes | No | $0.02 | [Titan Text Embeddings V2](https://aws.amazon.com/blogs/machine-learning/get-started-with-amazon-titan-text-embeddings-v2-a-new-state-of-the-art-embeddings-model-on-amazon-bedrock/) |
| `BAAI/bge-multilingual-gemma2` | CloudFerro (Sherlock) | 3584 | **Yes** (incl. Polish) | No | 0.52 PLN | [Model card (HuggingFace)](https://huggingface.co/BAAI/bge-multilingual-gemma2), [Sherlock pricing](https://sherlock.cloudferro.com/pl#pricing) |
| `intfloat/e5-mistral-7b-instruct` | CloudFerro (Sherlock) | 4096 | **Yes** (incl. Polish) | No | 0.52 PLN | [Model card (HuggingFace)](https://huggingface.co/intfloat/e5-mistral-7b-instruct), [Sherlock pricing](https://sherlock.cloudferro.com/pl#pricing) |
| `BAAI/bge-m3` | ARK Labs | 1024 | **Yes** (100+ languages incl. Polish) | No | $0.01 | [Model card (HuggingFace)](https://huggingface.co/BAAI/bge-m3), [ARK Labs pricing](https://ark-labs.cloud/pricing/) |

The active model is configured via the `EMBEDDING_MODEL` environment variable.

### Language Handling

Lenie nie ma automatycznego etapu tłumaczenia. Treść i zapytania są osadzane w języku źródłowym,
dlatego aktywna konfiguracja musi wskazywać model wielojęzyczny. Modele historyczne pozostają w
słowniku DB, aby istniejące wektory można było odczytać, ale anglojęzyczny
`dunzhang/stella_en_1.5B_v5` nie jest już dostępny do generowania nowych embeddingów.

## Indexing Strategy

There is no vector index: a similarity query is an exact sequential scan over the rows of one model, which takes about half a second for ~11.7k vectors of 3584 dimensions on the NAS. `halfvec` halves the storage compared with `vector` and returned the same top 20 results for 200 test queries.

An HNSW index was measured and not added: it answers in 50-100 ms but misses about 2% of the top 20 (up to 70% for single queries), and with filters it needs `hnsw.iterative_scan = relaxed_order` or it returns only a few rows. The thresholds for revisiting this are in [ADR-020](adr/adr-020-search-indexing-deferred.md). An index must be built over `embedding::halfvec(N)` (up to 4000 dimensions) and `get_similar()` must use the same expression.

### Adding a New Model

Add the model to the `embedding_models` set in [`backend/library/embedding.py`](../backend/library/embedding.py). The column accepts any dimension, so no schema change is needed.

## Similarity Search

Similarity search uses **cosine distance** (`<=>` operator in pgvector). The query:

1. Converts user's search text into an embedding vector (using the same model as stored embeddings)
2. Finds rows in `document_embeddings` where `model` matches
3. Ranks results by `1 - (embedding <=> query_vector)` (cosine similarity, 1.0 = identical)
4. Filters out results below a minimum similarity threshold (default: 0.30)
5. Joins with `documents` to return document metadata

**Important**: Search queries and stored embeddings must use the **same model**. Vectors from different models are not comparable.

## Model Comparison for Polish Language

Since the project primarily collects Polish-language content, choosing the right embedding model is critical. The table below summarizes quality and cost trade-offs for Polish text.

| Model | Polish Quality | Cost/1M tokens | Dimensions | Recommendation |
|-------|---------------|----------------|-----------|----------------|
| `BAAI/bge-multilingual-gemma2` | SOTA (best on [MTEB-pl](https://arxiv.org/abs/2405.10138), [MIRACL](https://huggingface.co/BAAI/bge-multilingual-gemma2)) | 0.52 PLN | 3584 | **Best quality** for Polish |
| `BAAI/bge-m3` | Very good (100+ languages) | $0.01 (~0.04 PLN) | 1024 | **Best price/quality ratio** |
| `intfloat/e5-mistral-7b-instruct` | Good | 0.52 PLN | 4096 | Same price as gemma2, lower Polish quality |
| `amazon.titan-embed-text-v2:0` | Limited | $0.02 | 1024 | OK if already using AWS |
| `amazon.titan-embed-text-v1` | Limited | $0.10 | 1536 | Legacy, not recommended |
| `text-embedding-ada-002` | Limited | $0.10 | 1536 | Legacy, expensive; prefer a multilingual model |

**Recommended models:**

- **Highest quality**: `BAAI/bge-multilingual-gemma2` — state-of-the-art on Polish benchmarks ([MTEB-pl](https://arxiv.org/abs/2405.10138)), native Polish support, no translation needed. Higher cost and larger vectors (3584 dim).
- **Best value**: `BAAI/bge-m3` — very good multilingual quality at ~13x lower cost than gemma2. Smaller vectors (1024 dim) mean less storage and faster search.

For more details on Polish embedding benchmarks, see [PL-MTEB: Polish Massive Text Embedding Benchmark](https://arxiv.org/abs/2405.10138) and [MMTEB: Massive Multilingual Text Embedding Benchmark](https://arxiv.org/abs/2502.13595).

## Index versions

`EMBEDDING_INDEX_VERSION` (default 1) selects which rows search reads and which splitter writers use
(`backend/library/embedding_chunking.py`): 1 splits Markdown without merging short pieces; 2 packs sentences
to about 1200 characters, removes noise and embeds the title and section with the text (stored text stays
without them). Version 2 must not be switched on before every document has version 2 rows.

Version 2 rows are built by `python -m library.embedding_index_backfill` (in the backend container): dry run
by default, `--apply` builds, a repeated run resumes and rebuilds documents edited meanwhile. Version 1 rows
stay. Switch only after it reports nothing pending, then restart the backend and workers.

Retrieval quality is measured with `backend/imports/evaluate_search_quality.py` on
`backend/tests/fixtures/search_quality_queries.json`; the current result is
[search-quality-baseline.json](search-quality-baseline.json) (stored vectors) and
[search-quality-sample-v2.json](search-quality-sample-v2.json) (version 1 against version 2 on a sample).

### Links

A link's vector is built from its title and summary. Until 2026-12-28 no step of the normal import created
it: only the manually run `documents_pipeline.py` did, and it does not run on the NAS, so most links could be
found by words only. The worker job `link_embedding` (every 15 minutes,
`backend/library/link_embeddings.py`) embeds links that have no vector of the active version or whose title or
summary changed, up to 500 per run. `python -m library.link_embeddings [--apply]` does the same without a limit.

### Findings behind version 2 and open points

Measured on the NAS corpus before version 2 (`BAAI/bge-multilingual-gemma2`):

- Similarity depends strongly on fragment length: fragments under 50 characters were 9% of rows and 67% of the
  top 20 results. A partial index migration therefore ranks migrated documents worse than the rest.
- Short fragments came mostly (82%) from splitting that never merged pieces, not from the analysis chunks.
- On the sampled documents, packed sentences with the title and section beat the old split (hit@1 0.95 vs 0.54).

Open:

- Short texts (links: title and summary) score higher than fragments of full texts; search compensates with a
  fixed penalty ([search-hybrid.md](search-hybrid.md#scalanie-obu-nóg-stan-bieżący)).
- Version 1 rows are still stored; removing them is a data change and ends the possibility to switch back.
- Webpages and videos without chunk review are embedded only by the manually run `documents_pipeline.py`.
- `nas-health` does not warn about new fragments under 50 characters.

## Relationship to Documents

- Each document (`documents`) can have **multiple embedding rows** — one per text chunk (for long documents split into parts) or one per model.
- Deleting a document (`documents`) automatically deletes all its embeddings via `ON DELETE CASCADE`.
- The `embedding_delete(document_id, model)` method removes all embeddings of a document and model, in every index version, before re-generating them (idempotent update).
