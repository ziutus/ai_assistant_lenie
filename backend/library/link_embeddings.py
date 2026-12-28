"""Vectors of link documents (title + summary), for the ``link_embedding`` job.

A link has no text to analyse, so no review step ever indexes it. This picks up
every link whose vector is missing or describes an older title or summary,
however the link was added.

    python -m library.link_embeddings                     # dry run
    python -m library.link_embeddings --apply             # embed everything pending
"""

import argparse
import os
import sys
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from library import embedding
from library.config_loader import load_config
from library.db.engine import get_session
from library.db.models import Document, DocumentEmbedding
from library.document_repository import DocumentRepository
from library.embedding_chunking import active_index_version

BATCH_SIZE = 32
JOB_LIMIT = 500


def link_text(title: str | None, summary: str | None) -> str:
    return " ".join(part.strip() for part in (title, summary) if part and part.strip())


def pending_links(session: Session, model: str, limit: int | None = None) -> list[tuple[int, str, str]]:
    """``(document_id, text, language)`` of links whose active-version vector is missing or stale."""
    version = active_index_version()
    stored = defaultdict(list)
    for document_id, row_text in session.execute(
        select(DocumentEmbedding.document_id, DocumentEmbedding.text)
        .join(Document, Document.id == DocumentEmbedding.document_id)
        .where(Document.document_type == "link", DocumentEmbedding.model == model,
               DocumentEmbedding.index_version == version)
    ):
        stored[document_id].append(row_text)

    pending = []
    for document_id, title, summary, language in session.execute(
        select(Document.id, Document.title, Document.summary, Document.language)
        .where(Document.document_type == "link")
        .order_by(Document.id.desc())  # newest first: they are the ones being looked for
    ):
        text = link_text(title, summary)
        if text and stored.get(document_id) != [text]:
            pending.append((document_id, text, language or "pl"))
            if limit is not None and len(pending) >= limit:
                break
    return pending


def embed_links(session: Session, model: str, limit: int | None = None) -> dict:
    """Embed pending links, one committed batch at a time. Raises when the provider fails a whole batch."""
    version = active_index_version()
    pending = pending_links(session, model, limit)
    repo = DocumentRepository(session)
    report = {"pending": len(pending), "embedded": 0, "failed": 0}
    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start:start + BATCH_SIZE]
        session.rollback()  # no open transaction while waiting for the provider
        results = embedding.get_embeddings(model, [text for _, text, _ in batch])
        ready = [(item, result) for item, result in zip(batch, results)
                 if result.status == "success" and result.embedding]
        if not ready:
            raise RuntimeError(f"embedding failed: {results[0].error_message or results[0].status}")
        for (document_id, text, language), result in ready:
            repo.embedding_delete(document_id, model, index_version=version)
            repo.embedding_add(document_id, result.embedding, language, text, text, model, index_version=version)
            document = session.get(Document, document_id)
            if document.processing_status == "READY_FOR_EMBEDDING":
                document.processing_status = "EMBEDDING_EXIST"
        session.commit()
        report["embedded"] += len(ready)
        report["failed"] += len(batch) - len(ready)
    return report


def execute_link_embedding(session: Session, job=None) -> dict:
    return embed_links(session, load_config().require("EMBEDDING_MODEL"), limit=JOB_LIMIT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--apply", action="store_true", help="write rows and pay for embeddings (default: dry run)")
    args = parser.parse_args(argv)
    if not args.apply:
        os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"
    model = load_config().require("EMBEDDING_MODEL")
    session = get_session()
    try:
        if args.apply:
            print(embed_links(session, model))
        else:
            pending = pending_links(session, model)
            print(f"pending links: {len(pending)}, characters: {sum(len(text) for _, text, _ in pending)}")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
