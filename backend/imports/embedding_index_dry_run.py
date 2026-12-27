#!/usr/bin/env python3
"""What building index version 2 for the whole corpus would produce. No model calls, no writes.

Covers the documents that have version 1 embeddings of the active model:
number of fragments, their length distribution, estimated tokens and cost.

Usage (NAS database: see imports/CLAUDE.md for the environment variables):
    cd backend
    PYTHONPATH=. .venv/Scripts/python imports/embedding_index_dry_run.py
"""

import json
import logging
import os
from collections import defaultdict

os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"

from sqlalchemy import func, select, text, true  # noqa: E402

import library.document_repository as document_repository  # noqa: E402
from library.config_loader import load_config  # noqa: E402
from library.db.engine import get_session  # noqa: E402
from library.db.models import Document, DocumentEmbedding  # noqa: E402
from library.embedding_chunking import INDEX_VERSION_LEGACY, INDEX_VERSION_PACKED, fragments_per_part  # noqa: E402
from library.embedding_index_sources import document_sources  # noqa: E402

CHARS_PER_TOKEN = 3.54  # measured on the NAS corpus, docs/embedding-quality-review.md
BUCKETS = (50, 200, 500, 1000, 1500, 2000, 4000)


def bucket(length: int) -> str:
    low = 0
    for high in BUCKETS:
        if length < high:
            return f"{low}-{high - 1}"
        low = high
    return f">={low}"


def main() -> None:
    logging.basicConfig(level=logging.ERROR)
    model = load_config().require("EMBEDDING_MODEL")
    session = get_session()
    try:
        has_column = session.execute(text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'document_embeddings' AND column_name = 'index_version'")).first()
        if not has_column:
            # Database before the migration: every row is version 1.
            document_repository._index_version_condition = lambda *_args, **_kwargs: true()
        version1 = document_repository._index_version_condition(DocumentEmbedding, INDEX_VERSION_LEGACY)

        rows = dict(session.execute(
            select(DocumentEmbedding.document_id, func.count())
            .where(DocumentEmbedding.model == model, version1)
            .group_by(DocumentEmbedding.document_id)
        ).all())
        groups = defaultdict(lambda: {"documents": 0, "version1_rows": 0, "version2_rows": 0, "chars": 0,
                                      "documents_without_fragments": 0})
        lengths = defaultdict(int)
        longest = 0
        for document_id, old_rows in sorted(rows.items()):
            doc = session.get(Document, document_id)
            sources = document_sources(session, doc, model)
            if sources is None:
                name, new = "links (copied, not re-embedded)", None
            else:
                name = ("approved chunks" if sources[0].chunk_id is not None
                        else "Obsidian notes" if doc.document_type == "obsidian_note" else "whole documents")
                new = [f for part in fragments_per_part(
                    [(s.text, s.topic) for s in sources], version=INDEX_VERSION_PACKED, title=doc.title)
                    for f in part]
            group = groups[name]
            group["documents"] += 1
            group["version1_rows"] += old_rows
            if new is None:
                group["version2_rows"] += old_rows
            else:
                group["version2_rows"] += len(new)
                group["documents_without_fragments"] += not new
                for f in new:
                    group["chars"] += len(f.embed_text)
                    lengths[bucket(len(f.text))] += 1
                    longest = max(longest, len(f.embed_text))
            session.expunge_all()

        price = session.execute(text(
            "SELECT input_price_per_million, currency FROM llm_pricing "
            "WHERE model = :model AND effective_to IS NULL ORDER BY effective_from DESC LIMIT 1"),
            {"model": model}).first()
        total = {key: sum(g[key] for g in groups.values()) for key in next(iter(groups.values()))}
        for group in [*groups.values(), total]:
            group["estimated_tokens"] = round(group["chars"] / CHARS_PER_TOKEN)
            if price:
                group[f"estimated_cost_{price.currency}"] = round(
                    group["estimated_tokens"] * float(price.input_price_per_million) / 1e6, 3)
        order = [bucket(n) for n in (0, *BUCKETS)]
        print(json.dumps({
            "model": model, "groups": groups, "total": total,
            "version2_body_lengths": {b: lengths[b] for b in order if b in lengths},
            "longest_embedded_text": longest,
        }, ensure_ascii=False, indent=2))
    finally:
        session.rollback()
        session.close()


if __name__ == "__main__":
    main()
