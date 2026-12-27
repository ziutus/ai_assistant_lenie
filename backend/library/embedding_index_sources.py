"""Where the text of a document's embeddings comes from, for building an index version.

Read-only. Used by the dry run and the retrieval evaluation; a backfill should
use the same function.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

import library.document_repository as document_repository
from library.db.models import Document, DocumentChunk, DocumentEmbedding
from library.embedding_chunking import INDEX_VERSION_LEGACY


@dataclass(frozen=True)
class Source:
    text: str
    topic: str | None = None
    chunk_id: int | None = None


def document_sources(session: Session, doc: Document, model: str) -> list[Source] | None:
    """Sources of ``doc``, chosen from what its version 1 rows were built from.

    ``None`` means the rows are copied unchanged (links: title + summary).
    """
    from library.article_cleaner import strip_image_markers
    from library.article_quality import remove_photo_caption_lines

    if doc.document_type == "link":
        return None
    chunk_ids = select(DocumentEmbedding.chunk_id).where(
        DocumentEmbedding.document_id == doc.id,
        DocumentEmbedding.model == model,
        document_repository._index_version_condition(DocumentEmbedding, INDEX_VERSION_LEGACY),
        DocumentEmbedding.chunk_id.is_not(None),
    )
    chunks = session.execute(
        select(DocumentChunk.id, DocumentChunk.topic, DocumentChunk.corrected_text, DocumentChunk.original_text)
        .where(DocumentChunk.id.in_(chunk_ids))
        .order_by(DocumentChunk.run_id, DocumentChunk.position)
    ).all()
    if chunks:
        return [
            Source(remove_photo_caption_lines(c.corrected_text or c.original_text or ""), c.topic, c.id)
            for c in chunks
        ]
    text = doc.text_md or doc.text or ""
    if not text.strip():
        # A video without a transcript: version 1 embedded its description.
        text = doc.summary or ""
    if doc.document_type == "webpage":
        text = strip_image_markers(text)
    return [Source(text)]
