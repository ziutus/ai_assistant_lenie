"""Build embedding index version 2 next to version 1. Run before switching EMBEDDING_INDEX_VERSION.

    python -m library.embedding_index_backfill                     # dry run: what is pending and what it costs
    python -m library.embedding_index_backfill --apply             # build; run again until nothing is pending
    python -m library.embedding_index_backfill --apply --limit 20  # a first batch

It lives in ``library/`` because the backend image does not contain ``imports/``.

* Population: every document with version 1 rows of the active model, whatever
  its type (recipes and Obsidian notes included).
* A document is done when its version 2 rows hold exactly the fragments the
  splitter produces now, so an interrupted run resumes where it stopped and a
  document edited since its build is rebuilt.
* One transaction per document; a failed request leaves that document as it was.
* Link rows are copied, not embedded again. Chunk text is read as stored: the
  paid paragraphization of ``generate_embeddings_from_run`` is never called.
* Version 1 rows, processing statuses and documents are not modified.
* Every request is recorded in ``llm_usage_logs`` with the document id.
"""

import argparse
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from library import embedding
from library.config_loader import load_config
from library.db.engine import get_session
from library.db.models import Document, DocumentEmbedding, LlmPricing, LlmUsageLog
from library.embedding_chunking import INDEX_VERSION_LEGACY, INDEX_VERSION_PACKED, active_index_version, fragments_per_part
from library.embedding_index_sources import document_sources
from library.llm_usage.context import document_usage_context

logger = logging.getLogger(__name__)

BATCH_SIZE = 32
CHARS_PER_TOKEN = 3.54  # measured on the household corpus, docs/embeddings.md
MAX_CONSECUTIVE_FAILURES = 5


@dataclass(frozen=True)
class Row:
    text: str
    embed_text: str
    language: str
    chunk_id: int | None = None
    vector: object = None  # set for copied rows, which need no request


@dataclass
class Plan:
    document_id: int
    rows: list[Row] = field(default_factory=list)
    complete: bool = False


def plan_document(session: Session, document_id: int, model: str) -> Plan:
    """The version 2 rows ``document_id`` should have, and whether it already has them."""
    doc = session.get(Document, document_id)
    stored = session.execute(
        select(DocumentEmbedding).where(DocumentEmbedding.document_id == document_id,
                                        DocumentEmbedding.model == model)
        .order_by(DocumentEmbedding.id)
    ).scalars().all()
    version1 = [r for r in stored if r.index_version == INDEX_VERSION_LEGACY]
    version2 = [r for r in stored if r.index_version == INDEX_VERSION_PACKED]
    language = next((r.language for r in version1 if r.language), None) or doc.language or "pl"

    sources = document_sources(session, doc, model)
    if sources is None:
        rows = [Row(r.text, r.text, r.language or language, r.chunk_id, r.embedding) for r in version1]
    else:
        parts = fragments_per_part([(s.text, s.topic) for s in sources], version=INDEX_VERSION_PACKED,
                                   title=doc.title)
        rows = [Row(f.text, f.embed_text, language, source.chunk_id)
                for source, part in zip(sources, parts)
                for f in part]
    complete = Counter((r.chunk_id, r.text) for r in version2) == Counter((r.chunk_id, r.text) for r in rows)
    return Plan(document_id, rows, complete)


def build_document(session: Session, plan: Plan, model: str) -> None:
    """Embed and store one plan; all of its rows or none. Raises when a request fails."""
    session.rollback()  # no open transaction while waiting for the provider
    vectors = [row.vector for row in plan.rows]
    missing = [i for i, row in enumerate(plan.rows) if row.vector is None]
    with document_usage_context(plan.document_id):
        for start in range(0, len(missing), BATCH_SIZE):
            positions = missing[start:start + BATCH_SIZE]
            results = embedding.get_embeddings(model, [plan.rows[i].embed_text for i in positions])
            for position, result in zip(positions, results):
                if result.status != "success" or not result.embedding:
                    raise RuntimeError(f"embedding failed: {result.error_message or result.status}")
                vectors[position] = result.embedding
    try:
        session.execute(delete(DocumentEmbedding).where(
            DocumentEmbedding.document_id == plan.document_id, DocumentEmbedding.model == model,
            DocumentEmbedding.index_version == INDEX_VERSION_PACKED))
        session.add_all(DocumentEmbedding(
            document_id=plan.document_id, language=row.language, text=row.text, text_original=row.text,
            embedding=vector, model=model, chunk_id=row.chunk_id, index_version=INDEX_VERSION_PACKED,
        ) for row, vector in zip(plan.rows, vectors))
        session.commit()
    except Exception:
        session.rollback()
        raise


def run(session: Session, model: str, *, apply: bool, limit: int | None = None,
        document_ids: list[int] | None = None, progress=print) -> dict:
    """Plan (and with ``apply`` build) every pending document. Returns the counts."""
    query = select(DocumentEmbedding.document_id).where(
        DocumentEmbedding.model == model,
        DocumentEmbedding.index_version == INDEX_VERSION_LEGACY).distinct()
    if document_ids:
        query = query.where(DocumentEmbedding.document_id.in_(document_ids))
    ids = sorted(session.scalars(query).all())

    report = {"documents": len(ids), "complete": 0, "pending": 0, "built": 0, "failed": [],
              "rows_to_write": 0, "fragments_to_embed": 0, "characters_to_embed": 0, "stopped": False}
    consecutive_failures = 0
    for number, document_id in enumerate(ids, 1):
        plan = plan_document(session, document_id, model)
        if plan.complete:
            report["complete"] += 1
        elif limit is not None and report["built"] + len(report["failed"]) >= limit:
            report["pending"] += 1
        else:
            paid = [r for r in plan.rows if r.vector is None]
            report["rows_to_write"] += len(plan.rows)
            report["fragments_to_embed"] += len(paid)
            report["characters_to_embed"] += sum(len(r.embed_text) for r in paid)
            if not apply:
                report["pending"] += 1
            else:
                try:
                    build_document(session, plan, model)
                    report["built"] += 1
                    consecutive_failures = 0
                except Exception as exc:  # one bad document must not stop the run
                    session.rollback()
                    logger.warning("Document %s: %s", document_id, exc)
                    report["failed"].append(document_id)
                    consecutive_failures += 1
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        report["stopped"] = True
                        break
                if number % 50 == 0:
                    progress(f"{number}/{len(ids)} documents, {report['built']} built, "
                             f"{len(report['failed'])} failed")
        session.expunge_all()
    session.rollback()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--apply", action="store_true", help="write rows and pay for embeddings (default: dry run)")
    parser.add_argument("--limit", type=int, help="build at most this many pending documents")
    parser.add_argument("--document-id", type=int, action="append", help="only these documents (repeatable)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    if not args.apply:
        os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"

    if active_index_version() != INDEX_VERSION_LEGACY:
        print("EMBEDDING_INDEX_VERSION is already switched: version 1 rows no longer describe the documents. "
              "Nothing done.")
        return 2
    model = load_config().require("EMBEDDING_MODEL")
    session = get_session()
    try:
        started = session.scalar(select(func.now()))
        report = run(session, model, apply=args.apply, limit=args.limit, document_ids=args.document_id)
        tokens = round(report["characters_to_embed"] / CHARS_PER_TOKEN)
        price = session.execute(select(LlmPricing).where(
            LlmPricing.model == model, LlmPricing.effective_to.is_(None))).scalars().first()
        print(f"\nmodel: {model}\ndocuments with version 1: {report['documents']}, already built: "
              f"{report['complete']}, built now: {report['built']}, still pending: {report['pending']}, "
              f"failed: {len(report['failed'])}")
        estimate = ""
        if price and price.input_price_per_million is not None:
            estimate = f", about {tokens * float(price.input_price_per_million) / 1e6:.2f} {price.currency}"
        print(f"rows: {report['rows_to_write']}, fragments to embed: {report['fragments_to_embed']}, "
              f"estimated tokens: {tokens}{estimate}")
        if args.apply:
            spent = session.execute(select(
                func.coalesce(func.sum(LlmUsageLog.prompt_tokens), 0),
                func.coalesce(func.sum(LlmUsageLog.cost_amount), 0), func.max(LlmUsageLog.cost_currency),
            ).where(LlmUsageLog.operation == "embedding", LlmUsageLog.created_at >= started,
                    LlmUsageLog.document_id.is_not(None))).one()
            print(f"recorded in llm_usage_logs since the start (document embeddings): {spent[0]} tokens, "
                  f"{spent[1]:.4f} {spent[2] or ''}")
        if report["failed"]:
            print(f"failed documents: {report['failed']}")
        if report["stopped"]:
            print(f"stopped after {MAX_CONSECUTIVE_FAILURES} failures in a row; run again later")
        return 1 if report["failed"] else 0
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main())
