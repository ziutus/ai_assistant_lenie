#!/usr/bin/env python3
"""Measure search quality on a fixed query set. Reads the database only.

For every query in ``tests/fixtures/search_quality_queries.json`` it reports,
separately for the semantic leg (``get_similar``) and for the hybrid result of
``SearchService``: hit@1, recall@5, recall@10, MRR@10 and the share of short
fragments among the top 20.

The only paid calls are embeddings (query vectors, and with ``--sample`` the
fragments of the sampled documents). They go straight to CloudFerro Sherlock,
so nothing is written to ``llm_usage_logs``; ``--cache`` avoids paying twice.

``--sample`` compares index versions that are NOT in the database: it ranks only
the expected documents, once with their stored version 1 vectors and once with
version 2 fragments built and embedded in memory.

Usage (NAS database: see imports/CLAUDE.md for the environment variables):
    cd backend
    PYTHONPATH=. .venv/Scripts/python imports/evaluate_search_quality.py --cache /tmp/vectors.json
    PYTHONPATH=. .venv/Scripts/python imports/evaluate_search_quality.py --sample --cache /tmp/vectors.json
"""

import argparse
import hashlib
import json
import logging
import math
import os
import subprocess
from collections import Counter
from datetime import date
from pathlib import Path

# Every connection of this process is read-only, including ones opened by libraries.
os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"

from sqlalchemy import func, select, text, true  # noqa: E402

import library.document_repository as document_repository  # noqa: E402
import library.search_service as search_service  # noqa: E402
from library.api.cloudferro.sherlock.sherlock_embedding import sherlock_create_embeddings  # noqa: E402
from library.config_loader import load_config  # noqa: E402
from library.db.engine import get_session  # noqa: E402
from library.db.models import Document, DocumentEmbedding  # noqa: E402
from library.embedding_chunking import INDEX_VERSION_LEGACY, INDEX_VERSION_PACKED, fragments_per_part  # noqa: E402
from library.embedding_index_sources import document_sources  # noqa: E402
from library.models.embedding_result import EmbeddingResult  # noqa: E402
from library.search.types import SearchFilters  # noqa: E402

DEFAULT_QUERIES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "search_quality_queries.json"
TOP = 20
RANKING_ROWS = 300
BATCH = 32
PRICE_PLN_PER_MILLION = 0.5


class Embedder:
    """Embeddings with a file cache and a hard token limit."""

    def __init__(self, model: str, cache_path: str | None, max_tokens: int):
        self.model, self.cache_path, self.max_tokens, self.tokens = model, cache_path, max_tokens, 0
        self.cache = {}
        if cache_path and os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as handle:
                self.cache = json.load(handle)

    def _key(self, value: str) -> str:
        return hashlib.sha256(f"{self.model}\0{value}".encode()).hexdigest()

    def __call__(self, texts: list[str]) -> list[list[float]]:
        missing = list(dict.fromkeys(t for t in texts if self._key(t) not in self.cache))
        for start in range(0, len(missing), BATCH):
            batch = missing[start:start + BATCH]
            if self.tokens + sum(len(t) for t in batch) / 3 > self.max_tokens:
                raise SystemExit(f"Token limit {self.max_tokens} would be exceeded after {self.tokens} tokens")
            response = sherlock_create_embeddings(batch, self.model)
            if response.status_code != 200 or not response.embedding:
                raise SystemExit(f"Embedding request failed: HTTP {response.status_code}")
            self.tokens += response.prompt_tokens or 0
            for item, value in zip(sorted(response.embedding, key=lambda d: d["index"]), batch):
                self.cache[self._key(value)] = item["embedding"]
            if self.cache_path:
                with open(self.cache_path, "w", encoding="utf-8") as handle:
                    json.dump(self.cache, handle)
        return [self.cache[self._key(t)] for t in texts]


def metrics(ranks: list[int | None]) -> dict:
    total = len(ranks)
    return {
        "queries": total,
        "hit@1": round(sum(r == 1 for r in ranks) / total, 3),
        "recall@5": round(sum(bool(r) and r <= 5 for r in ranks) / total, 3),
        "recall@10": round(sum(bool(r) and r <= 10 for r in ranks) / total, 3),
        "mrr@10": round(sum(1 / r for r in ranks if r and r <= 10) / total, 3),
    }


def rank_of(expected: int, document_ids: list[int]) -> int | None:
    ordered = list(dict.fromkeys(document_ids))
    return ordered.index(expected) + 1 if expected in ordered else None


def summarise(queries: list[dict], ranks: list[int | None], lengths: list[int]) -> dict:
    result = metrics(ranks)
    result["top20_below_50"] = round(sum(n < 50 for n in lengths) / len(lengths), 3) if lengths else 0.0
    result["top20_below_200"] = round(sum(n < 200 for n in lengths) / len(lengths), 3) if lengths else 0.0
    result["by_kind"] = {
        kind: metrics([r for q, r in zip(queries, ranks) if q["kind"] == kind])
        for kind in sorted({q["kind"] for q in queries})
    }
    return result


def evaluate_database(session, queries, embedder, model, index_version) -> tuple[dict, list[dict]]:
    """Both search legs against the rows of one index version stored in the database."""
    vectors = dict(zip((q["query"] for q in queries), embedder([q["query"] for q in queries])))
    search_service.embedding.get_embedding = lambda model, text: EmbeddingResult(  # noqa: ARG005
        text=text, embedding=vectors[text], status="success")
    repo = document_repository.DocumentRepository(session)
    service = search_service.SearchService(session, index_version=index_version)
    service._get_model = lambda: model

    semantic_ranks, hybrid_ranks, semantic_lengths, hybrid_lengths, details = [], [], [], [], []
    for query in queries:
        # Like SearchService: recipes are searched semantically only when the query asks for them.
        rows = repo.get_similar(
            vectors[query["query"]], model, limit=RANKING_ROWS, index_version=index_version,
            include_recipes=search_service.SearchService._asks_for_recipes(query["query"], SearchFilters())) or []
        semantic_ranks.append(rank_of(query["document_id"], [r["document_id"] for r in rows]))
        semantic_lengths += [len((r["text"] or "").strip()) for r in rows[:TOP]]
        hybrid = service.search(query["query"], SearchFilters(), limit=TOP)
        hybrid_ranks.append(rank_of(query["document_id"], [r["document_id"] for r in hybrid]))
        # Only results that show a matched fragment; lexical-only ones show the document start.
        hybrid_lengths += [len((r["text"] or "").strip()) for r in hybrid if r.get("semantic_similarity")]
        details.append({**query, "semantic_rank": semantic_ranks[-1], "hybrid_rank": hybrid_ranks[-1]})
    return {
        "semantic": summarise(queries, semantic_ranks, semantic_lengths),
        "hybrid": summarise(queries, hybrid_ranks, hybrid_lengths),
    }, details


def _cosine_ranking(query: list[float], rows: list[tuple[int, int, list[float]]]):
    """Rows (document_id, length, vector) ordered by cosine similarity to ``query``."""
    def norm(v):
        return math.sqrt(math.sumprod(v, v)) or 1.0

    query_norm = norm(query)
    scored = [(math.sumprod(query, vector) / (query_norm * norm(vector)), document_id, length)
              for document_id, length, vector in rows]
    return sorted(scored, reverse=True)


def evaluate_sample(session, queries, embedder, model) -> dict:
    """Stored version 1 against in-memory version 2, ranking the expected documents only."""
    ids = sorted({q["document_id"] for q in queries})
    stored = session.execute(
        select(DocumentEmbedding.document_id, DocumentEmbedding.text, DocumentEmbedding.embedding).where(
            DocumentEmbedding.document_id.in_(ids), DocumentEmbedding.model == model,
            document_repository._index_version_condition(DocumentEmbedding, INDEX_VERSION_LEGACY))
    ).all()
    version1 = [(r.document_id, len((r.text or "").strip()), r.embedding.to_list()) for r in stored]
    # Same rule as get_similar(): short fragments count only for documents that have nothing longer.
    has_long = {document_id for document_id, length, _ in version1
                if length >= document_repository.MIN_SEMANTIC_FRAGMENT_CHARS}
    version1 = [r for r in version1
                if r[1] >= document_repository.MIN_SEMANTIC_FRAGMENT_CHARS or r[0] not in has_long]

    built = []
    for doc in session.scalars(select(Document).where(Document.id.in_(ids))).all():
        sources = document_sources(session, doc, model)
        if sources is None:  # links keep their single title + summary row
            built += [(doc.id, row) for row in version1 if row[0] == doc.id]
            continue
        for part in fragments_per_part(
                [(s.text, s.topic) for s in sources], version=INDEX_VERSION_PACKED, title=doc.title):
            built += [(doc.id, f) for f in part]
    texts = [f.embed_text for _, f in built if not isinstance(f, tuple)]
    vectors = iter(embedder(texts))
    version2 = [f if isinstance(f, tuple) else (document_id, len(f.text), next(vectors))
                for document_id, f in built]

    query_vectors = embedder([q["query"] for q in queries])
    result = {}
    for name, rows in (("version 1", version1), ("version 2", version2)):
        ranks, lengths = [], []
        for query, vector in zip(queries, query_vectors):
            ranking = _cosine_ranking(vector, rows)
            ranks.append(rank_of(query["document_id"], [document_id for _, document_id, _ in ranking]))
            lengths += [length for _, _, length in ranking[:TOP]]
        result[name] = {"rows": len(rows), **summarise(queries, ranks, lengths)}
    return result


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              check=True, cwd=Path(__file__).parent).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    parser.add_argument("--index-version", type=int, default=INDEX_VERSION_LEGACY)
    parser.add_argument("--sample", action="store_true", help="compare version 2 built in memory with version 1")
    parser.add_argument("--cache", help="JSON file with vectors of earlier runs")
    parser.add_argument("--output", type=Path, help="write the full result as JSON")
    parser.add_argument("--max-tokens", type=int, default=250_000)
    args = parser.parse_args()

    queries = json.loads(args.queries.read_text(encoding="utf-8"))["queries"]
    model = load_config().require("EMBEDDING_MODEL")
    embedder = Embedder(model, args.cache, args.max_tokens)
    session = get_session()
    try:
        has_column = session.execute(text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'document_embeddings' AND column_name = 'index_version'")).first()
        if not has_column:
            if args.index_version != INDEX_VERSION_LEGACY:
                raise SystemExit("This database has no index_version column: only version 1 exists")
            # Database before the migration: every row is version 1.
            document_repository._index_version_condition = lambda *_args, **_kwargs: true()

        public = Counter(session.scalars(select(Document.is_private).where(
            Document.id.in_({q["document_id"] for q in queries}))).all())
        if public[True]:
            raise SystemExit("The query set points at a private document")

        report = {
            "date": date.today().isoformat(), "commit": _commit(), "model": model,
            "queries": len(queries), "documents": len({q["document_id"] for q in queries}),
        }
        if args.sample:
            report["sample"] = evaluate_sample(session, queries, embedder, model)
        else:
            report["index_version"] = args.index_version
            report["rows"] = session.scalar(select(func.count()).select_from(DocumentEmbedding).where(
                DocumentEmbedding.model == model,
                document_repository._index_version_condition(DocumentEmbedding, args.index_version)))
            report["results"], report["details"] = evaluate_database(
                session, queries, embedder, model, args.index_version)
    finally:
        session.rollback()
        session.close()

    report["paid_tokens"] = embedder.tokens
    report["paid_pln_net"] = round(embedder.tokens * PRICE_PLN_PER_MILLION / 1e6, 4)
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
