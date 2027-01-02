"""SQLAlchemy ORM models for documents and document_embeddings tables.

Provides:
- Lookup models: ``DocumentStatusType``, ``DocumentStatusErrorType``,
  ``DocumentType``, ``EmbeddingModel``
- ``Document`` — Single Table Inheritance model for documents
- 6 STI subclasses: LinkDocument, YouTubeDocument, MovieDocument, etc.
- ``DocumentEmbedding`` — model for document_embeddings with pgvector support
"""

import datetime
import decimal
import logging
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    JSON,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    inspect,
    select,
    text as sa_text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship, validates
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.types import UserDefinedType

from library.contact_channels import sync_contact_channels
from library.publisher_domain import normalize_publisher_domain, registrable_domain
from library.url_normalization import canonicalize_url

from pgvector.sqlalchemy import HALFVEC

from library.db.engine import Base
from library.models.stalker_document_status import StalkerDocumentStatus
from library.models.stalker_document_status_error import StalkerDocumentStatusError
from library.models.stalker_document_type import StalkerDocumentType

logger = logging.getLogger(__name__)


class GeographyPoint(UserDefinedType):
    """PostGIS WGS84 point, kept small to avoid a GeoAlchemy dependency."""

    cache_ok = True

    def get_col_spec(self, **_kw):
        return "GEOGRAPHY(POINT,4326)"


DOCUMENT_TYPE_LOOKUP = {
    "movie": StalkerDocumentType.movie.name,
    "youtube": StalkerDocumentType.youtube.name,
    "link": StalkerDocumentType.link.name,
    "webpage": StalkerDocumentType.webpage.name,
    "website": StalkerDocumentType.webpage.name,
    "sms": StalkerDocumentType.text_message.name,
    "text_message": StalkerDocumentType.text_message.name,
    "text": StalkerDocumentType.text.name,
    "email": StalkerDocumentType.email.name,
    "social_media_post": StalkerDocumentType.social_media_post.name,
    "social": StalkerDocumentType.social_media_post.name,
    "obsidian_note": StalkerDocumentType.obsidian_note.name,
    "recipe": StalkerDocumentType.recipe.name,
}

PROCESSING_STATUS_LOOKUP = {
    "ERROR_DOWNLOAD": StalkerDocumentStatus.ERROR.name,
    "ERROR": StalkerDocumentStatus.ERROR.name,
    "URL_ADDED": StalkerDocumentStatus.URL_ADDED.name,
    "NEED_TRANSCRIPTION": StalkerDocumentStatus.NEED_TRANSCRIPTION.name,
    "TRANSCRIPTION_DONE": StalkerDocumentStatus.TRANSCRIPTION_DONE.name,
    "TRANSCRIPTION_IN_PROGRESS": StalkerDocumentStatus.TRANSCRIPTION_IN_PROGRESS.name,
    "NEED_MANUAL_REVIEW": StalkerDocumentStatus.NEED_MANUAL_REVIEW.name,
    "READY_FOR_EMBEDDING": StalkerDocumentStatus.READY_FOR_EMBEDDING.name,
    "EMBEDDING_EXIST": StalkerDocumentStatus.EMBEDDING_EXIST.name,
    "DOCUMENT_INTO_DATABASE": StalkerDocumentStatus.DOCUMENT_INTO_DATABASE.name,
    "NEED_CLEAN_TEXT": StalkerDocumentStatus.NEED_CLEAN_TEXT.name,
    "NEED_CLEAN_MD": StalkerDocumentStatus.NEED_CLEAN_MD.name,
    "TEXT_TO_MD_DONE": StalkerDocumentStatus.NEED_CLEAN_MD.name,
    "MD_SIMPLIFIED": StalkerDocumentStatus.MD_SIMPLIFIED.name,
    "TRANSCRIPTION_DONE_AND_SPLIT_BY_CHAPTERS": StalkerDocumentStatus.TRANSCRIPTION_DONE_AND_SPLIT_BY_CHAPTERS.name,
    "TEMPORARY_ERROR": StalkerDocumentStatus.TEMPORARY_ERROR.name,
    "NEED_LLM_ANALYSIS": StalkerDocumentStatus.NEED_LLM_ANALYSIS.name,
}

PROCESSING_ERROR_CODE_LOOKUP = {
    None: StalkerDocumentStatusError.NONE.name,
    "NONE": StalkerDocumentStatusError.NONE.name,
    "ERROR_DOWNLOAD": StalkerDocumentStatusError.ERROR_DOWNLOAD.name,
    "LINK_SUMMARY_MISSING": StalkerDocumentStatusError.LINK_SUMMARY_MISSING.name,
    "TITLE_MISSING": StalkerDocumentStatusError.TITLE_MISSING.name,
    "TEXT_MISSING": StalkerDocumentStatusError.TEXT_MISSING.name,
    "NO_URL_ERROR": StalkerDocumentStatusError.NO_URL_ERROR.name,
    "EMBEDDING_ERROR": StalkerDocumentStatusError.EMBEDDING_ERROR.name,
    "REGEX_ERROR": StalkerDocumentStatusError.REGEX_ERROR.name,
    "TEXT_TO_MD_ERROR": StalkerDocumentStatusError.TEXT_TO_MD_ERROR.name,
    "NO_CAPTIONS_AVAILABLE": StalkerDocumentStatusError.NO_CAPTIONS_AVAILABLE.name,
    "CAPTIONS_LANGUAGE_MISMATCH": StalkerDocumentStatusError.CAPTIONS_LANGUAGE_MISMATCH.name,
    "CAPTIONS_FETCH_ERROR": StalkerDocumentStatusError.CAPTIONS_FETCH_ERROR.name,
    "TRANSCRIPTION_ERROR": StalkerDocumentStatusError.TRANSCRIPTION_ERROR.name,
    "TRANSCRIPTION_INSUFFICIENT_FUNDS": StalkerDocumentStatusError.TRANSCRIPTION_INSUFFICIENT_FUNDS.name,
}


# ---------------------------------------------------------------------------
# Lookup tables (B-94/B-95 — DDL, B-96 — ORM models)
# ---------------------------------------------------------------------------


class DocumentStatusType(Base):
    __tablename__ = "processing_status_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    def __repr__(self) -> str:
        return f"DocumentStatusType(id={self.id!r}, name={self.name!r})"


class DocumentStatusErrorType(Base):
    __tablename__ = "processing_error_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    def __repr__(self) -> str:
        return f"DocumentStatusErrorType(id={self.id!r}, name={self.name!r})"


class DocumentType(Base):
    __tablename__ = "document_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    def __repr__(self) -> str:
        return f"DocumentType(id={self.id!r}, name={self.name!r})"


class EmbeddingModel(Base):
    __tablename__ = "embedding_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)

    def __repr__(self) -> str:
        return f"EmbeddingModel(id={self.id!r}, name={self.name!r})"


class DiscoverySource(Base):
    """Discovery source lookup — how the user found a document (NOT its author).

    documents.discovery_source_id references id (stage 11d normalization;
    the old name-based fk_source with ON UPDATE CASCADE is gone — renaming a
    source only edits this row, documents follow via the id). Deactivated
    sources stay valid on existing documents but disappear from pickers
    (GET /sources?active=1). The HTTP wire format keeps the NAME (`source`
    field) — resolution to id happens in DocumentService/set_discovery_source.
    """

    __tablename__ = "discovery_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    # Knowledge-source fields (library/knowledge_sources.py): what kind of place the knowledge came from
    # (a course, a newsletter, a channel...), how far the user got with it and what they think of it.
    kind: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str | None] = mapped_column(String(20))
    started_on: Mapped[datetime.date | None] = mapped_column(Date)
    finished_on: Mapped[datetime.date | None] = mapped_column(Date)
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    review_note: Mapped[str | None] = mapped_column(Text)
    obsidian_note_path: Mapped[str | None] = mapped_column(Text)

    @classmethod
    def ensure(cls, session: Session, name: str) -> "DiscoverySource | None":
        """Return the discovery-source row for ``name``, creating it if missing.

        Single get-or-create used by Document.set_discovery_source() and
        POST /sources — any write path may introduce a new source safely.
        """
        name = (name or "").strip()
        if not name:
            return None
        # A SELECT does not find pending instances before an explicit flush
        # when autoflush is disabled. Reuse one already staged in this unit of
        # work so two documents with the same new source cannot enqueue
        # duplicate rows and violate discovery_sources.name at commit time.
        for pending in session.new:
            if isinstance(pending, cls) and pending.name == name:
                return pending
        existing = session.execute(
            select(cls).where(cls.name == name)
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        row = cls(name=name)
        session.add(row)
        return row

    def __repr__(self) -> str:
        return f"DiscoverySource(id={self.id!r}, name={self.name!r}, is_active={self.is_active!r})"


class Collection(Base):
    """Thematic collection a document belongs to (ADR-017: 1:N via collection_id)."""

    __tablename__ = "collections"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )


class FeedSource(Base):
    """Persistent feed configuration; YAML is only a migration seed."""
    __tablename__ = "feed_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    channel_id: Mapped[str | None] = mapped_column(String(128))
    # Explicit creator mapping for a monitored YouTube channel.  This is not
    # inferred from the feed name: a channel may have a different public
    # creator name, and feeds can be renamed independently.
    author_name: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(10), nullable=False, server_default=sa_text("'pl'"))
    collection_id: Mapped[int | None] = mapped_column(ForeignKey("collections.id", ondelete="SET NULL"))
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    default_topic_group_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    auto_detect_countries: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    # Stages (ner, periods, events, tones) run by the worker right after captions; see channel_auto_analysis.py.
    auto_analysis: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    auto_import: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    auto_import_after: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    discovery_source_id: Mapped[int | None] = mapped_column(ForeignKey("discovery_sources.id", ondelete="SET NULL"))
    default_state: Mapped[str] = mapped_column(String(50), nullable=False, server_default=sa_text("'URL_ADDED'"))
    field_mapping: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    skip_url_patterns: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    skip_title_patterns: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    last_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_successful_import_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Topic(Base):
    """User-managed topic linking documents, contacts and chat records."""

    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    items: Mapped[list["TopicItem"]] = relationship(back_populates="topic", cascade="all, delete-orphan")

    __table_args__ = (
        Index("uq_topics_active_lower_name", sa_text("lower(name)"), unique=True,
              postgresql_where=sa_text("archived_at IS NULL"), sqlite_where=sa_text("archived_at IS NULL")),
    )


class TopicItem(Base):
    """Polymorphic membership; entity existence is checked by topic_service."""

    __tablename__ = "topic_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id", ondelete="CASCADE"), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    topic: Mapped["Topic"] = relationship(back_populates="items")

    __table_args__ = (
        CheckConstraint("entity_type IN ('document', 'contact', 'contact_group_event', "
                        "'chat_conversation', 'chat_message')",
                        name="ck_topic_items_entity_type"),
        UniqueConstraint("topic_id", "entity_type", "entity_id", name="uq_topic_items_entity"),
        Index("idx_topic_items_entity", "entity_type", "entity_id"),
    )


class ContentGroup(Base):
    """Shared user-managed topic or work-priority group."""

    __tablename__ = "content_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    priority_rank: Mapped[int | None] = mapped_column(Integer)
    # Months a feed item saved under "Może kiedyś" stays valid when it has this topic; NULL = the household default.
    retention_months: Mapped[int | None] = mapped_column(Integer)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("content_groups.id", ondelete="SET NULL"), index=True)
    # One-line scope of a topic, sent to the suggestion model next to the name; NULL = name only.
    description: Mapped[str | None] = mapped_column(String(300))
    archived_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("kind IN ('topic', 'priority')", name="ck_content_groups_kind"),
        CheckConstraint("parent_id IS NULL OR (kind='topic' AND parent_id <> id)", name="ck_content_groups_parent_kind"),
        CheckConstraint("retention_months IS NULL OR (kind = 'topic' AND retention_months BETWEEN 1 AND 120)", name="ck_content_groups_retention_months"),
        CheckConstraint(
            "(kind = 'topic' AND priority_rank IS NULL) OR (kind = 'priority' AND priority_rank BETWEEN 1 AND 100)",
            name="ck_content_groups_priority_rank",
        ),
        Index("uq_content_groups_active_lower_name", sa_text("lower(name)"), unique=True, postgresql_where=sa_text("archived_at IS NULL")),
    )
    feed_item_memberships: Mapped[list["FeedItemGroupMembership"]] = relationship(
        back_populates="group", cascade="all, delete-orphan", overlaps="groups,group_memberships",
    )
    document_memberships: Mapped[list["DocumentGroupMembership"]] = relationship(
        back_populates="group", cascade="all, delete-orphan", overlaps="groups,group_memberships",
    )
    chunk_memberships: Mapped[list["DocumentChunkGroupMembership"]] = relationship(
        back_populates="group", cascade="all, delete-orphan", overlaps="groups,group_memberships",
    )
    suggestions: Mapped[list["ContentGroupSuggestion"]] = relationship(back_populates="group")
    feed_items: Mapped[list["FeedItem"]] = relationship(
        secondary="feed_item_group_memberships", back_populates="groups",
        overlaps="feed_item_memberships,group_memberships,group,feed_item",
    )
    documents: Mapped[list["Document"]] = relationship(
        secondary="document_group_memberships", back_populates="groups",
        overlaps="document_memberships,group_memberships,group,document",
    )
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        secondary="document_chunk_group_memberships", back_populates="groups",
        overlaps="chunk_memberships,group_memberships,group,chunk",
    )


class FeedReviewReason(Base):
    __tablename__ = "feed_review_reasons"
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    system: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    selectable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("100"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class FeedItem(Base):
    __tablename__ = "feed_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    feed_source_id: Mapped[int] = mapped_column(ForeignKey("feed_sources.id", ondelete="RESTRICT"), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("''"))
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    raw_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(40), nullable=False, server_default=sa_text("'new'"))
    first_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    saved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    saved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    review_note: Mapped[str | None] = mapped_column(Text)
    review_reason: Mapped[str | None] = mapped_column(String(40), ForeignKey("feed_review_reasons.code", name="fk_feed_items_review_reason"))
    llm_discussion_status: Mapped[str | None] = mapped_column(String(10))
    llm_discussion_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    llm_discussion_done_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    llm_discussion_result: Mapped[str | None] = mapped_column(Text)
    ignored_pattern: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        UniqueConstraint("feed_source_id", "canonical_url", name="uq_feed_items_source_canonical"),
        CheckConstraint(
            "status IN ('new','llm_analysis_requested','saved_for_later','imported','skipped','ignored','error')",
            name="ck_feed_items_status",
        ),
        Index("idx_feed_items_source_status", "feed_source_id", "status"),
        Index("idx_feed_items_status_first_seen", "status", "first_seen_at"),
        Index("idx_feed_items_status_saved_at", "status", "saved_at"),
        CheckConstraint(
            "llm_discussion_status IS NULL OR llm_discussion_status IN ('open','done')",
            name="ck_feed_items_llm_discussion_status",
        ),
        Index("idx_feed_items_llm_discussion", "llm_discussion_status", "llm_discussion_at",
              postgresql_where=sa_text("llm_discussion_status IS NOT NULL")),
    )
    group_memberships: Mapped[list["FeedItemGroupMembership"]] = relationship(
        back_populates="feed_item", cascade="all, delete-orphan", overlaps="groups",
    )
    groups: Mapped[list[ContentGroup]] = relationship(
        secondary="feed_item_group_memberships", back_populates="feed_items",
        overlaps="group_memberships,feed_item",
    )


class FeedReviewDecision(Base):
    __tablename__ = "feed_review_decisions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(32), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(32))
    feed_item_id: Mapped[int] = mapped_column(ForeignKey("feed_items.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[str] = mapped_column(String(40), nullable=False)
    new_status: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    new_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    previous_saved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    previous_review_reason: Mapped[str | None] = mapped_column(String(40))
    previous_ignored_pattern: Mapped[str | None] = mapped_column(Text)
    previous_group_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    new_group_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    metadata_json: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    undone_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    feed_item: Mapped[FeedItem] = relationship()


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default=sa_text("'queued'"))
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    progress: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("3"))
    available_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    initiated_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    __table_args__ = (
        CheckConstraint("type IN ('feed_check','feed_check_all','feed_auto_import','feed_daily','content_group_suggest','document_prepare','entity_enrichment','channel_auto_analysis','legacy_aws_pull','obsidian_reimport','tool_candidate_detect','retention_sweep','model_catalog_check','whatsapp_sync','whatsapp_groups_sync','gcp_ingest_pull','finish_chapter_analysis','link_embedding')", name="ck_jobs_type"),
    )


class ScheduledTask(Base):
    """Application-owned definitions for all jobs created by the coordinator."""

    __tablename__ = "scheduled_tasks"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("TRUE"))
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    times: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now(),
    )


class FeedItemGroupMembership(Base):
    __tablename__ = "feed_item_group_memberships"

    feed_item_id: Mapped[int] = mapped_column(ForeignKey("feed_items.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("content_groups.id", ondelete="RESTRICT"), primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'manual'"))
    source_suggestion_id: Mapped[int | None] = mapped_column(ForeignKey("content_group_suggestions.id", ondelete="SET NULL"))
    feed_item: Mapped[FeedItem] = relationship(back_populates="group_memberships", overlaps="groups")
    group: Mapped[ContentGroup] = relationship(back_populates="feed_item_memberships", overlaps="groups,group_memberships")
    __table_args__ = (
        CheckConstraint("source IN ('manual', 'llm_suggestion')", name="ck_feed_item_group_memberships_source"),
        CheckConstraint("(source = 'llm_suggestion' AND source_suggestion_id IS NOT NULL) OR (source <> 'llm_suggestion' AND source_suggestion_id IS NULL)", name="ck_feed_item_group_memberships_suggestion_source"),
        Index("idx_feed_item_group_memberships_group_id", "group_id"),
    )


class DocumentGroupMembership(Base):
    __tablename__ = "document_group_memberships"

    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("content_groups.id", ondelete="RESTRICT"), primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'manual'"))
    source_suggestion_id: Mapped[int | None] = mapped_column(ForeignKey("content_group_suggestions.id", ondelete="SET NULL"))
    document: Mapped["Document"] = relationship(back_populates="group_memberships", overlaps="groups")
    group: Mapped[ContentGroup] = relationship(back_populates="document_memberships", overlaps="groups,group_memberships")
    __table_args__ = (
        CheckConstraint("source IN ('manual', 'feed_import', 'chrome_link', 'llm_suggestion')", name="ck_document_group_memberships_source"),
        CheckConstraint("(source = 'llm_suggestion' AND source_suggestion_id IS NOT NULL) OR (source <> 'llm_suggestion' AND source_suggestion_id IS NULL)", name="ck_document_group_memberships_suggestion_source"),
        Index("idx_document_group_memberships_group_id", "group_id"),
    )


class PromptTemplate(Base):
    """One immutable version of an LLM prompt, edited from the UI.

    Editing never changes a row: it inserts the next ``version`` of the same
    ``(task, variant)``. At most one version per pair is ``is_active``; runs
    remember the template they used so models and wordings can be compared.
    """

    __tablename__ = "prompt_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    task: Mapped[str] = mapped_column(String(50), nullable=False)
    variant: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    system_template: Mapped[str | None] = mapped_column(Text)
    user_template: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        UniqueConstraint("task", "variant", "version", name="uq_prompt_templates_version"),
        Index("uq_prompt_templates_active", "task", "variant", unique=True, postgresql_where=sa_text("is_active")),
    )


class ContentGroupSuggestionRun(Base):
    __tablename__ = "content_group_suggestion_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    feed_item_id: Mapped[int | None] = mapped_column(ForeignKey("feed_items.id", ondelete="CASCADE"))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(30), nullable=False)
    prompt_template_id: Mapped[int | None] = mapped_column(ForeignKey("prompt_templates.id", ondelete="SET NULL"))
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    catalog_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    raw_result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_amount: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 10))
    cost_currency: Mapped[str | None] = mapped_column(String(3))
    cost_status: Mapped[str | None] = mapped_column(String(20))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    suggestions: Mapped[list["ContentGroupSuggestion"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    __table_args__ = (
        CheckConstraint("(feed_item_id IS NOT NULL) <> (document_id IS NOT NULL)", name="ck_content_group_suggestion_runs_one_target"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'error')", name="ck_content_group_suggestion_runs_status"),
        Index("uq_active_feed_group_suggestion_run", "feed_item_id", unique=True, postgresql_where=sa_text("feed_item_id IS NOT NULL AND status IN ('queued','running')")),
        Index("uq_active_document_group_suggestion_run", "document_id", unique=True, postgresql_where=sa_text("document_id IS NOT NULL AND status IN ('queued','running')")),
    )


class ContentGroupSuggestion(Base):
    __tablename__ = "content_group_suggestions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("content_group_suggestion_runs.id", ondelete="CASCADE"), nullable=False)
    group_id: Mapped[int] = mapped_column(ForeignKey("content_groups.id", ondelete="RESTRICT"), nullable=False)
    confidence: Mapped[decimal.Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'pending'"))
    membership_created: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    run: Mapped[ContentGroupSuggestionRun] = relationship(back_populates="suggestions")
    group: Mapped[ContentGroup] = relationship(back_populates="suggestions")
    __table_args__ = (
        UniqueConstraint("run_id", "group_id"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_content_group_suggestions_confidence"),
        CheckConstraint("status IN ('pending', 'accepted', 'dismissed', 'reverted')", name="ck_content_group_suggestions_status"),
    )


class FeedItemLlmAnalysis(Base):
    __tablename__ = "feed_item_llm_analyses"
    id: Mapped[int] = mapped_column(primary_key=True)
    feed_item_id: Mapped[int] = mapped_column(ForeignKey("feed_items.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'requested'"))
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    claimed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_by: Mapped[str | None] = mapped_column(String(255))
    prompt_payload: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    recommendation: Mapped[str | None] = mapped_column(String(30))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("uq_feed_item_active_llm", "feed_item_id", unique=True,
                            postgresql_where=sa_text("status IN ('requested', 'claimed')")),)


class DocumentLlmAnalysis(Base):
    __tablename__ = "document_llm_analyses"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'requested'"))
    requested_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    claimed_by: Mapped[str | None] = mapped_column(String(255))
    input_payload: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    next_status: Mapped[str | None] = mapped_column(String(50))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))


class Language(Base):
    """Known language lookup backing the /search languages filter picker.

    documents.language stays free text (String(10), not FK'd to this
    table) — language detection and every import path that writes it keep
    working unchanged; this is a curated "known good" reference list, not
    a hard constraint. Seeded by migration f3a4b5c6d7e8 from the distinct
    codes observed in production after folding case/region variants.
    """

    __tablename__ = "languages"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name_pl: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"Language(id={self.id!r}, code={self.code!r})"


class Publisher(Base):
    """Portal which published a document (not its discovery/information source)."""

    __tablename__ = "publishers"

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    domains: Mapped[list["PublisherDomain"]] = relationship(
        back_populates="publisher", cascade="all, delete-orphan",
    )

    @classmethod
    def ensure(cls, session: Session, domain: str) -> "Publisher | None":
        """Return the publisher owning `domain`, creating both if missing.

        `domain` must already be a registrable domain (see
        library/publisher_domain.registrable_domain()) — this only
        case-folds it, it does not re-derive the registrable domain, so
        callers control exactly what a "publisher" groups by. Mirrors
        DiscoverySource.ensure()'s get-or-create/pending-flush pattern.
        """
        domain = normalize_publisher_domain(domain)
        if not domain:
            return None
        for pending in session.new:
            if isinstance(pending, PublisherDomain) and pending.domain == domain:
                return pending.publisher
        existing = session.execute(
            select(PublisherDomain).where(PublisherDomain.domain == domain)
        ).scalar_one_or_none()
        if existing is not None:
            return existing.publisher
        publisher = cls(canonical_name=domain)
        session.add(publisher)
        session.add(PublisherDomain(domain=domain, publisher=publisher))
        return publisher


class PublisherDomain(Base):
    """Globally unique, normalized hostname belonging to one publisher."""

    __tablename__ = "publisher_domains"

    id: Mapped[int] = mapped_column(primary_key=True)
    publisher_id: Mapped[int] = mapped_column(
        ForeignKey("publishers.id", ondelete="CASCADE"), nullable=False,
    )
    domain: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    publisher: Mapped["Publisher"] = relationship(back_populates="domains")


# ---------------------------------------------------------------------------
# Document — Single Table Inheritance on documents
# ---------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (CheckConstraint(
        "country_llm_mode IN ('none', 'local', 'remote')", name="ck_documents_country_llm_mode",
    ),)

    country_llm_mode: Mapped[str | None] = mapped_column(String(6), nullable=True)

    # Primary key
    id: Mapped[int] = mapped_column(primary_key=True)

    # Content fields (order matches DDL in 03-create-table.sql)
    summary: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    language: Mapped[str | None] = mapped_column(String(10))
    tags: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)
    paywall: Mapped[bool | None] = mapped_column(Boolean, server_default=sa_text("false"))
    # The source may require an authenticated session even when the content
    # is not paid (e.g. a Facebook post). This is separate from paywall.
    requires_login: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    # Platform for social posts (e.g. facebook, linkedin); NULL for other documents.
    social_platform: Mapped[str | None] = mapped_column(String(30))
    title: Mapped[str | None] = mapped_column(Text)
    # When the document entered Lenie (stage 11g rename from created_at) —
    # distinct from published_on, which is when the content was published.
    ingested_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime, server_default=sa_text("CURRENT_TIMESTAMP"),
    )

    # FK columns — reference lookup tables by name (ADR-010)
    document_type: Mapped[str] = mapped_column(
        String(50), ForeignKey("document_types.name"), nullable=False,
    )

    # How the user discovered this content (e.g. "own", "unknow.news", "friend").
    # Used to evaluate recommendation source quality over time — NOT who created
    # the content. FK by id since stage 11d; the wire format stays the NAME —
    # writers resolve it via set_discovery_source() (auto-creates unknown names).
    discovery_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("discovery_sources.id"), index=True,
    )
    discovery_source: Mapped["DiscoverySource | None"] = relationship("DiscoverySource")
    publisher_id: Mapped[int | None] = mapped_column(
        ForeignKey("publishers.id", ondelete="SET NULL"), index=True,
    )
    publisher: Mapped["Publisher | None"] = relationship("Publisher")
    published_on: Mapped[datetime.date | None] = mapped_column(Date)
    # How published_on was set — "manual" (reviewer typed it on /chunks), "llm"
    # (extract_publication_date), or "relative" (resolve_relative_publication_date
    # — a relative-date artifact like "Wczoraj, HH:MM" resolved deterministically
    # against ingested_at, no LLM call). NULL for legacy/import-set values
    # (unknown provenance). Lets a future pass find documents where the
    # automatic pipeline never found a date, to build deterministic per-portal
    # rules — the same workflow document_removed_lines already does for
    # cleanup rules. ck_documents_published_on_method enforces this set.
    published_on_method: Mapped[str | None] = mapped_column(String(10))
    original_id: Mapped[str | None] = mapped_column(Text)
    # Stable mailbox identity for email documents.  Deliberately separate from
    # byline: a display name is not a reliable key for sender-specific rules.
    email_sender: Mapped[str | None] = mapped_column(String(320), index=True)
    # SHA-256 of the source file's content (obsidian_note documents only) —
    # lets the reimport job (Story 42.2) tell an unchanged file apart from an
    # edited one without trusting Obsidian Sync's file mtime, which is not
    # guaranteed to survive cross-device sync.
    obsidian_source_hash: Mapped[str | None] = mapped_column(String(64))
    # Personal-data warning for user content, distinct from source paywall/requires_login.
    is_private: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    # Short LLM-generated retrieval aliases, e.g. "audyt NDA, sprawdzenie umowy".
    # Separate from the controlled thematic taxonomy in ``tags``.
    search_terms: Mapped[str | None] = mapped_column(Text)
    search_terms_prompt_version: Mapped[str | None] = mapped_column(String(64))
    chunk_prompt_versions: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    # Which segmentation prompt shaped the current text (paragraphs / chapters / outline); cleared by other edits.
    segmentation_prompt_versions: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    document_length: Mapped[int | None] = mapped_column(Integer)
    chapter_list: Mapped[str | None] = mapped_column(Text)
    chapter_notes: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    chapter_types: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # Stages of the text analysis marked as done by hand ({stage: ISO time}), see library/analysis_progress.py.
    analysis_progress_marks: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    outline_md: Mapped[str | None] = mapped_column(Text)
    outline_anchors: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    video_description: Mapped[str | None] = mapped_column(Text)

    processing_status: Mapped[str] = mapped_column(
        String(50), ForeignKey("processing_status_types.name"),
        nullable=False, server_default="URL_ADDED",
    )
    processing_error_code: Mapped[str | None] = mapped_column(
        String, ForeignKey("processing_error_types.name"), nullable=True,
    )

    text_raw: Mapped[str | None] = mapped_column(Text)
    transcript_job_id: Mapped[str | None] = mapped_column(Text)
    ai_summary_needed: Mapped[bool | None] = mapped_column(Boolean, server_default=sa_text("false"))
    # Content creator: YouTube channel name, article author, etc. — metadata about who made it.
    # Multiple authors are stored comma-separated; the structured links live in
    # document_persons (role="author"), this column is the display cache.
    byline: Mapped[str | None] = mapped_column(Text)
    # How byline was set — "manual" (reviewer typed it on /chunks), "llm"
    # (extract_author / pipeline step 11b2) or "html" (deterministic metadata
    # extraction). NULL for legacy/import-set values.
    # Mirrors published_on_method: lets a future pass find documents where the
    # byline extraction failed and a human had to fix it.
    byline_method: Mapped[str | None] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(Text)
    uuid: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True,
        server_default=func.gen_random_uuid(),
    )
    collection_id: Mapped[int | None] = mapped_column(
        ForeignKey("collections.id", ondelete="SET NULL"), index=True,
    )
    text_md: Mapped[str | None] = mapped_column(Text)
    footnote_marker_decisions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    # Raw LLM article extraction output (pre clean_article_text) — diagnostic only,
    # intentionally NOT exposed via dict()/API (used for article_cleaner regression checks).
    text_extracted: Mapped[str | None] = mapped_column(Text)
    transcript_needed: Mapped[bool | None] = mapped_column(Boolean, server_default=sa_text("false"))

    # Review & Obsidian tracking (Story 33.4, ADR-014)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    obsidian_note_paths: Mapped[list] = mapped_column(JSONB, server_default=sa_text("'[]'"))

    # Set when the last NER refresh (entity_service.refresh_document_entities)
    # found the ner_service unreachable — distinguishes "service down" from
    # "genuinely no entities found" so the reader can warn instead of staying
    # silently empty. Cleared on the next successful refresh (found or not).
    ner_unavailable_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    # Bumped by refresh_document_events/refresh_document_periods/refresh_document_tones
    # (library/timeline_events.py, time_periods.py, tones.py) every time they run,
    # regardless of how many rows they produce — lets the reader's Oś czasu/Ton/Okres
    # treści panels tell "never analyzed" apart from "analyzed, found nothing".
    enrichment_run_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    # Bumped by refresh_document_entities (library/entity_service.py) on every
    # successful run (found or not) — same "never checked" vs "checked, empty"
    # distinction as enrichment_run_at, but for the entities sidebar. Separate
    # from ner_unavailable_at, which only records the service-down failure case.
    entities_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    # Article quality ("staranność") assessment — JSONB: score 0-100, per-signal
    # penalties (photo captions, missing author, noise share, ...) and the LLM
    # rubric. Computed by library/article_quality.py at the end of an article-mode
    # analysis run, or on demand via POST /document/<id>/quality.
    quality: Mapped[dict | None] = mapped_column(JSONB)

    # Lookup-table relationships (many-to-one)
    document_type_ref: Mapped["DocumentType"] = relationship(
        foreign_keys=[document_type],
    )
    processing_status_ref: Mapped["DocumentStatusType"] = relationship(
        foreign_keys=[processing_status],
    )
    processing_error_code_ref: Mapped["DocumentStatusErrorType | None"] = relationship(
        foreign_keys=[processing_error_code],
    )

    # Relationship to embeddings
    embeddings: Mapped[list["DocumentEmbedding"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    group_memberships: Mapped[list["DocumentGroupMembership"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", overlaps="groups",
    )
    groups: Mapped[list[ContentGroup]] = relationship(
        secondary="document_group_memberships", back_populates="documents",
        overlaps="group_memberships,document",
    )

    # STI configuration
    __mapper_args__ = {"polymorphic_on": "document_type"}

    # Navigation fields (transient — populated by repository, NOT mapped columns)
    next_id = None
    next_type = None
    previous_id = None
    previous_type = None

    # --- Classmethods (Story 27.1) ---

    @classmethod
    def populate_neighbors(cls, session: Session, doc: "Document") -> None:
        """Populate transient navigation fields (next_id, next_type, previous_id, previous_type)."""
        next_row = session.execute(
            select(cls.id, cls.document_type)
            .where(cls.id > doc.id)
            .order_by(cls.id.asc())
            .limit(1)
        ).first()
        if next_row is not None:
            doc.next_id = next_row[0]
            doc.next_type = next_row[1]
        else:
            doc.next_id = None
            doc.next_type = None

        prev_row = session.execute(
            select(cls.id, cls.document_type)
            .where(cls.id < doc.id)
            .order_by(cls.id.desc())
            .limit(1)
        ).first()
        if prev_row is not None:
            doc.previous_id = prev_row[0]
            doc.previous_type = prev_row[1]
        else:
            doc.previous_id = None
            doc.previous_type = None

    @classmethod
    def get_by_id(cls, session: Session, doc_id: int, reach: bool = False) -> "Document | None":
        """Return document by primary key, or None if not found.

        When reach=True, populate transient navigation fields (next_id,
        next_type, previous_id, previous_type) with neighboring documents.
        """
        doc = session.get(cls, doc_id)
        if doc is None:
            return None
        if reach:
            cls.populate_neighbors(session, doc)
        return doc

    @classmethod
    def get_by_url(cls, session: Session, url: str) -> "Document | None":
        """Return a document matching the canonical identity of the URL."""
        return session.scalars(
            select(cls).where(cls.canonical_url == canonicalize_url(url))
        ).first()

    @validates("url")
    def _set_canonical_url(self, _key: str, value: str) -> str:
        self.canonical_url = canonicalize_url(value)
        return value

    # --- Domain methods (migrated from stalker_web_document.py) ---

    def set_segmentation_prompt_versions(self, versions: dict | None) -> None:
        """Record the prompts behind the text written in the same change (kept even when the labels repeat)."""
        self.segmentation_prompt_versions = versions or None
        flag_modified(self, "segmentation_prompt_versions")

    def set_search_terms(self, terms: str, prompt_version: str | None = None, *,
                         chunk_versions: list[str] | None = None) -> None:
        self.search_terms = terms
        self.search_terms_prompt_version = prompt_version
        versions = dict(self.chunk_prompt_versions or {})
        versions.pop("search_terms", None)
        if chunk_versions:
            versions["search_terms"] = chunk_versions
        self.chunk_prompt_versions = versions or None
        # Include both columns in the UPDATE even when only one changed in this session.
        # A concurrent write may have changed the other one since this row was read.
        flag_modified(self, "search_terms")
        flag_modified(self, "search_terms_prompt_version")

    def set_document_type(self, document_type: str) -> None:
        mapped_type = DOCUMENT_TYPE_LOOKUP.get(document_type)
        if mapped_type is None:
            raise ValueError(
                f"document_type must be one of 'movie', 'webpage', 'text_message', 'text', 'link', 'email', 'social_media_post', "
                f"'obsidian_note', 'recipe' not >{document_type}<"
            )
        self.document_type = mapped_type

    def set_processing_status(self, processing_status: str) -> None:
        mapped_state = PROCESSING_STATUS_LOOKUP.get(processing_status)
        if mapped_state is None:
            raise ValueError("processing_status must be one of the valid StalkerDocumentStatus values")
        self.processing_status = mapped_state

    def set_discovery_source(self, session: Session, name: str | None) -> None:
        """Resolve a discovery-source NAME (the HTTP wire format) to the FK.

        Unknown names are auto-created in discovery_sources (the stage-11d
        replacement for the old before_flush hook). Empty/whitespace names
        clear the FK — the pre-11d behaviour for blank `source` values.
        """
        name = (name or "").strip()
        if not name:
            self.discovery_source_id = None
            self.discovery_source = None
            return
        row = DiscoverySource.ensure(session, name)
        # A freshly created row has no id until flush; assigning the
        # relationship lets the unit of work fill the FK on flush.
        self.discovery_source = row

    def set_publisher_from_url(self, session: Session, url: str | None = None) -> None:
        """Resolve this document's URL to a Publisher via its registrable domain.

        Auto-creates an unknown domain's publisher (bootstrap-then-curate,
        same as set_discovery_source()/DiscoverySource.ensure()). Uses the
        registrable domain (library.publisher_domain.registrable_domain()),
        not the raw hostname, so multi-section sites sharing one
        organization's domain (tech.wp.pl, wiadomosci.wp.pl -> wp.pl)
        resolve to the same publisher, while sites merely sharing a public
        suffix (knf.gov.pl vs nik.gov.pl) or a multi-tenant hosting
        platform (foo.github.io vs bar.github.io) correctly stay distinct.
        """
        domain = registrable_domain(url if url is not None else self.url)
        self.publisher = Publisher.ensure(session, domain) if domain else None

    @property
    def discovery_source_name(self) -> str | None:
        """The discovery source's NAME — what the HTTP wire format exposes."""
        return self.discovery_source.name if self.discovery_source else None

    def set_processing_error_code(self, processing_error_code: str | None) -> None:
        mapped_state_error = PROCESSING_ERROR_CODE_LOOKUP.get(processing_error_code)
        if mapped_state_error is None:
            raise ValueError(
                f"processing_error_code must be one of the valid StalkerDocumentStatusError values, not >{processing_error_code}<"
            )
        self.processing_error_code = mapped_state_error

    def analyze(self) -> None:
        if self.processing_status == StalkerDocumentStatus.NEED_LLM_ANALYSIS.name:
            return None
        if self.processing_status == StalkerDocumentStatus.EMBEDDING_EXIST.name:
            return None

        # A webpage's raw source is its HTML in object storage; a copy of the text would only hide it.
        if not self.text_raw and self.document_type != StalkerDocumentType.webpage.name:
            logger.info("This is adding new entry, so raw text is equal to text")
            self.text_raw = self.text

        if self.document_type == StalkerDocumentType.link.name:
            self.text = None

    def validate(self) -> None:
        if self.processing_status == StalkerDocumentStatus.NEED_LLM_ANALYSIS.name:
            return None
        self.processing_error_code = StalkerDocumentStatusError.NONE.name

        if self.processing_status == StalkerDocumentStatus.EMBEDDING_EXIST.name:
            return None

        if not self.title or len(self.title) < 3:
            self.processing_status = StalkerDocumentStatus.NEED_MANUAL_REVIEW.name
            self.processing_error_code = StalkerDocumentStatusError.TITLE_MISSING.name

        if self.document_type == StalkerDocumentType.link.name:
            if not self.summary or len(self.summary) < 3:
                self.processing_status = StalkerDocumentStatus.NEED_MANUAL_REVIEW.name
                self.processing_error_code = StalkerDocumentStatusError.LINK_SUMMARY_MISSING.name

        if self.document_type == StalkerDocumentType.webpage.name:
            if not self.text or len(self.text) < 3:
                self.processing_status = StalkerDocumentStatus.NEED_MANUAL_REVIEW.name
                self.processing_error_code = StalkerDocumentStatusError.TEXT_MISSING.name

    def dict(self):
        ingested_at_str = self.ingested_at.strftime("%Y-%m-%d %H:%M:%S") if self.ingested_at else None
        return {
            "id": self.id,
            "next_id": self.next_id,
            "next_type": self.next_type,
            "previous_id": self.previous_id,
            "previous_type": self.previous_type,
            "summary": self.summary,
            "url": self.url,
            "canonical_url": self.canonical_url,
            "language": self.language,
            "tags": self.tags,
            "search_terms": self.search_terms,
            "text": self.text,
            "paywall": self.paywall,
            "requires_login": self.requires_login,
            "social_platform": self.social_platform,
            "title": self.title,
            "ingested_at": ingested_at_str,
            "document_type": self.document_type,
            # Wire format keeps the NAME under "source" (Chrome extension /
            # editor compatibility); the FK is exposed alongside it.
            "source": self.discovery_source_name,
            "discovery_source_id": self.discovery_source_id,
            "published_on": self.published_on,
            "published_on_method": self.published_on_method,
            "original_id": self.original_id,
            "email_sender": self.email_sender,
            "document_length": self.document_length,
            "chapter_list": self.chapter_list,
            "outline_md": self.outline_md,
            "outline_anchors": self.outline_anchors,
            "video_description": self.video_description,
            "processing_status": self.processing_status,
            "processing_error_code": self.processing_error_code or "NONE",
            "text_raw": self.text_raw,
            "transcript_job_id": self.transcript_job_id,
            "ai_summary_needed": self.ai_summary_needed,
            "byline": self.byline,
            "byline_method": self.byline_method,
            "note": self.note,
            "uuid": self.uuid,
            "collection_id": self.collection_id,
            "text_md": self.text_md,
            "transcript_needed": self.transcript_needed,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "obsidian_note_paths": self.obsidian_note_paths or [],
            "quality": self.quality,
            "is_private": self.is_private,
        }


# ---------------------------------------------------------------------------
# STI Subclasses — one per document_type, no extra columns
# ---------------------------------------------------------------------------


class LinkDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "link"}


class YouTubeDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "youtube"}


class MovieDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "movie"}


class WebpageDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "webpage"}


class TextMessageDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "text_message"}


class TextDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "text"}


class SocialMediaPostDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "social_media_post"}


class EmailDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "email"}


class ObsidianNoteDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "obsidian_note"}


class RecipeDocument(Document):
    __mapper_args__ = {"polymorphic_identity": "recipe"}


# ---------------------------------------------------------------------------
# DocumentEmbedding — vector embeddings for document chunks
# ---------------------------------------------------------------------------


class DocumentEmbedding(Base):
    __tablename__ = "document_embeddings"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    language: Mapped[str | None] = mapped_column(String(10))
    text: Mapped[str | None] = mapped_column(Text)
    text_original: Mapped[str | None] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(HALFVEC(), nullable=True)
    model: Mapped[str] = mapped_column(
        String(100), ForeignKey("embedding_models.name"), nullable=False,
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True,
    )
    # Which splitter produced the row, see library/embedding_chunking.py.
    index_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=sa_text("1"))
    created_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime, server_default=sa_text("CURRENT_TIMESTAMP"),
    )

    # Relationships
    document: Mapped["Document"] = relationship(back_populates="embeddings")
    model_ref: Mapped["EmbeddingModel"] = relationship(foreign_keys=[model])
    chunk: Mapped["DocumentChunk | None"] = relationship(foreign_keys=[chunk_id])


# ---------------------------------------------------------------------------
# TranscriptionLog — tracks transcription usage and costs
# ---------------------------------------------------------------------------


class TranscriptionLog(Base):
    __tablename__ = "transcription_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True,
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    speech_model: Mapped[str | None] = mapped_column(String(100))
    audio_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False)
    transcript_job_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime, server_default=sa_text("CURRENT_TIMESTAMP"),
    )

    document: Mapped["Document | None"] = relationship(foreign_keys=[document_id])

    @classmethod
    def get_usage_summary(cls, session: Session, provider: str | None = None) -> dict:
        """Return aggregated transcription usage: total cost, duration, count, grouped by provider."""
        query = select(
            cls.provider,
            func.sum(cls.cost_usd).label("spent_usd"),
            func.sum(cls.audio_duration_seconds).label("total_seconds"),
            func.count(cls.id).label("count"),
        ).group_by(cls.provider)

        if provider:
            query = query.where(cls.provider == provider)

        rows = session.execute(query).all()

        total_spent = 0.0
        total_seconds = 0
        total_count = 0
        by_provider = {}

        for row in rows:
            spent = float(row.spent_usd or 0)
            seconds = int(row.total_seconds or 0)
            count = int(row.count or 0)
            total_spent += spent
            total_seconds += seconds
            total_count += count
            by_provider[row.provider] = {
                "spent_usd": round(spent, 4),
                "minutes": seconds // 60,
                "count": count,
            }

        return {
            "total_spent_usd": round(total_spent, 4),
            "total_seconds": total_seconds,
            "total_minutes": total_seconds // 60,
            "transactions_count": total_count,
            "by_provider": by_provider,
        }


# ---------------------------------------------------------------------------
# ImportLog — tracks import script operations
# ---------------------------------------------------------------------------


class ImportLog(Base):
    __tablename__ = "import_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    script_name: Mapped[str] = mapped_column(String(100), nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'running'"))
    since_date: Mapped[datetime.date | None] = mapped_column(Date)
    until_date: Mapped[datetime.date | None] = mapped_column(Date)
    items_found: Mapped[int | None] = mapped_column(Integer, server_default=sa_text("0"))
    items_added: Mapped[int | None] = mapped_column(Integer, server_default=sa_text("0"))
    items_skipped: Mapped[int | None] = mapped_column(Integer, server_default=sa_text("0"))
    items_error: Mapped[int | None] = mapped_column(Integer, server_default=sa_text("0"))
    parameters: Mapped[dict | None] = mapped_column(JSONB, server_default=sa_text("'{}'"))
    error_message: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"ImportLog(id={self.id!r}, script_name={self.script_name!r}, "
            f"status={self.status!r}, started_at={self.started_at!r})"
        )


# ---------------------------------------------------------------------------
# Document Analysis — runs, chunks, topic sections
# ---------------------------------------------------------------------------


@event.listens_for(Document, "before_update")
def _prune_chunk_tag_prompt_versions(_mapper, _connection, row: Document) -> None:
    if not inspect(row).attrs.tags.history.has_changes():
        return
    versions = dict(row.chunk_prompt_versions or {})
    tags = {tag.strip() for tag in (row.tags or "").split(",")}
    for key in ("tags", "tagging"):
        remaining = {tag: labels for tag, labels in versions.pop(key, {}).items() if tag in tags}
        if remaining:
            versions[key] = remaining
    if versions != (row.chunk_prompt_versions or {}):
        row.chunk_prompt_versions = versions or None


_DOCUMENT_OUTPUT_PROMPTS = {
    "byline": "author_extraction",
    "byline_method": "author_extraction",
    "published_on": "publication_date_extraction",
    "published_on_method": "publication_date_extraction",
    "text_extracted": "article_extraction",
}


def _clear_document_output_prompt(row, value, old_value, attribute) -> None:
    if value != old_value:
        key = _DOCUMENT_OUTPUT_PROMPTS[attribute.key]
        versions = dict(row.chunk_prompt_versions or {})
        if key in versions:
            del versions[key]
            row.chunk_prompt_versions = versions or None


for _field in _DOCUMENT_OUTPUT_PROMPTS:
    event.listen(getattr(Document, _field), "set", _clear_document_output_prompt, active_history=True)


@event.listens_for(Document, "before_update")
def _clear_segmentation_prompt_versions(_mapper, _connection, row: Document) -> None:
    """A text written without saying which prompt shaped it (a human edit, a cleanup) loses the attribution."""
    attrs = inspect(row).attrs
    if attrs.text.history.has_changes() and not attrs.segmentation_prompt_versions.history.has_changes():
        row.segmentation_prompt_versions = None


class DocumentAnalysisRun(Base):
    __tablename__ = "document_analysis_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("5000"))
    synthesis: Mapped[str | None] = mapped_column(Text)
    prompt_versions: Mapped[dict[str, list[str]] | None] = mapped_column(JSONB(none_as_null=True))
    speakers: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'"))
    # mode: transcript (YouTube STT — rewrite + speakers) | article (clean markdown — no rewrite)
    mode: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=sa_text("'transcript'"),
    )
    # status: created | in_review | reviewed | superseded (replaced by a newer
    # run of the same document+scope before ever reaching reviewed — see
    # document_analysis_service.supersede_unfinished_runs)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=sa_text("'created'"),
    )
    # scope: human-readable analysed range (e.g. chapter title); NULL = whole document
    scope: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="DocumentChunk.position",
    )
    topic_sections: Mapped[list["DocumentTopicSection"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="DocumentTopicSection.position",
    )

    def __repr__(self) -> str:
        return f"DocumentAnalysisRun(id={self.id!r}, document_id={self.document_id!r}, model={self.model!r})"


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="CASCADE"), nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)         # TEMAT | ZRODLA | REKLAMA | SZUM
    topic: Mapped[str | None] = mapped_column(String(500))
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_text: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    prompt_versions: Mapped[dict[str, str] | None] = mapped_column(JSONB(none_as_null=True))
    seg_start: Mapped[int | None] = mapped_column(Integer)
    seg_end: Mapped[int | None] = mapped_column(Integer)
    rewrite_ratio: Mapped[int | None] = mapped_column(SmallInteger)
    # status: pending | approved | needs_reanalysis | split_requested | split | skipped
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=sa_text("'pending'"),
    )
    split_at_seg: Mapped[int | None] = mapped_column(Integer)
    split_first_type: Mapped[str | None] = mapped_column(String(20))
    split_second_type: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    obsidian_note_paths: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=sa_text("'{}'"),
    )
    # Reviewer flag: this TEMAT chunk is not worth a standalone Obsidian note
    # (too thin / not interesting). It stays in every other pipeline (still
    # embedded when approved) but drops out of the "chunks still missing an
    # Obsidian note" counter and filter.
    obsidian_note_not_needed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false"),
    )
    # Exact substrings a reviewer cut out of original_text (e.g. an ad spliced
    # mid-sentence into a transcript segment) via POST /chunk/<id>/remove_span.
    # Kept around (rather than only mutating original_text) so merge/split can
    # re-apply them when they rebuild text from raw transcript segments.
    removed_text_spans: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=sa_text("'{}'"),
    )

    run: Mapped["DocumentAnalysisRun"] = relationship(back_populates="chunks")
    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    group_memberships: Mapped[list["DocumentChunkGroupMembership"]] = relationship(
        back_populates="chunk", cascade="all, delete-orphan", overlaps="groups,chunk_memberships",
    )
    groups: Mapped[list[ContentGroup]] = relationship(
        secondary="document_chunk_group_memberships", back_populates="chunks",
        overlaps="group_memberships,chunk_memberships,group,chunk",
    )

    def __repr__(self) -> str:
        return f"DocumentChunk(id={self.id!r}, run_id={self.run_id!r}, position={self.position!r}, type={self.type!r})"


class DocumentChunkGroupMembership(Base):
    """Manual category assignment for one reader chapter backed by a chunk."""

    __tablename__ = "document_chunk_group_memberships"

    chunk_id: Mapped[int] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="CASCADE"), primary_key=True,
    )
    group_id: Mapped[int] = mapped_column(
        ForeignKey("content_groups.id", ondelete="RESTRICT"), primary_key=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    chunk: Mapped["DocumentChunk"] = relationship(back_populates="group_memberships")
    group: Mapped["ContentGroup"] = relationship(back_populates="chunk_memberships")


class DocumentTopicSection(Base):
    __tablename__ = "document_topic_sections"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="CASCADE"), nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)         # TEMAT | ZRODLA | REKLAMA | SZUM
    title: Mapped[str | None] = mapped_column(String(500))
    summary: Mapped[str | None] = mapped_column(Text)
    prompt_versions: Mapped[dict[str, list[str]] | None] = mapped_column(JSONB(none_as_null=True))
    chunk_positions: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    run: Mapped["DocumentAnalysisRun"] = relationship(back_populates="topic_sections")
    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return f"DocumentTopicSection(id={self.id!r}, run_id={self.run_id!r}, position={self.position!r})"


class DocumentRemovedLine(Base):
    """Line/block removed from a document during manual chunk review cleanup.

    Training data for improving article_cleaner.py / site_rules.json: what the
    automatic cleaner missed and a human had to remove. Claude Code/Codex rule
    reviews should only inspect ``pending`` rows and record a terminal decision
    using ``scripts/review_removed_lines.py``. Rows survive run/chunk
    deletion (FKs SET NULL) so aggregate queries (e.g. most-removed lines per
    portal, via join on documents.url) keep working over time.
    """

    __tablename__ = "document_removed_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="SET NULL"),
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
    )
    # source: manual (line removed in chunk-review UI) | szum_chunk (whole
    # SZUM/REKLAMA chunk dropped by apply_cleanup)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    line_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Lifecycle for cleaner-rule mining. Only ``pending`` rows should be
    # presented for analysis; terminal statuses prevent repeated review.
    review_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=sa_text("'pending'"),
    )
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    review_note: Mapped[str | None] = mapped_column(Text)
    rule_reference: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return f"DocumentRemovedLine(id={self.id!r}, document_id={self.document_id!r}, source={self.source!r})"


class TranscriptCorrection(Base):
    """Human-curated literal phrase corrections applied when STT text arrives.

    ``scope`` ``region`` binds a rule to a country (``country_slug`` = ``kraj-<slug>`` tag of the
    document, optionally narrowed to one channel through ``author``); only such rules may be a single word.
    """

    __tablename__ = "transcript_corrections"
    __table_args__ = (
        CheckConstraint("scope IN ('global', 'author', 'region')", name="ck_transcript_corrections_scope"),
        CheckConstraint(
            "(scope = 'global' AND author IS NULL AND country_slug IS NULL) OR "
            "(scope = 'author' AND author IS NOT NULL AND trim(author) <> '' AND country_slug IS NULL) OR "
            "(scope = 'region' AND country_slug IS NOT NULL AND trim(country_slug) <> '' "
            "AND (author IS NULL OR trim(author) <> ''))",
            name="ck_transcript_corrections_author",
        ),
        Index("uq_transcript_corrections_pattern_scope_author",
              sa_text("lower(pattern)"), "scope", sa_text("coalesce(author, '')"),
              sa_text("coalesce(country_slug, '')"), unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pattern: Mapped[str] = mapped_column(Text, nullable=False)
    replacement: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(String(10), nullable=False, server_default=sa_text("'global'"))
    author: Mapped[str | None] = mapped_column(Text)
    country_slug: Mapped[str | None] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now(),
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    last_hit_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)


class PersonTerritory(Base):
    """A country or a geopolitical macro-region a person is tied to, with the kind of tie.

    ``kind`` = ``country`` (``slug`` like the organization ties: ``jemen``, the slug of the ``kraj-<slug>`` tag) or
    ``region`` (``slug`` like ``bliski-wschod``, the slug of the ``miejsce-<slug>`` tag of
    library/geopolitical_region_gazetteer.py). ``relation``: citizen_of | holds_office_in | active_in | linked_to;
    one person may hold several rows, even for one territory (a citizen who also held office there). The optional
    ``valid_from`` / ``valid_to`` date a role ("rzecznik od 2026", "prezydent do 2012").
    """

    __tablename__ = "person_territories"
    __table_args__ = (
        UniqueConstraint("person_id", "kind", "slug", "relation", name="uq_person_territories_tie"),
        CheckConstraint("kind IN ('country', 'region')", name="ck_person_territories_kind"),
        Index("ix_person_territories_territory", "kind", "slug"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    relation: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    valid_from: Mapped[datetime.date | None] = mapped_column(Date)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class TranscriptCorrectionApplication(Base):
    """Audit row: what a stored correction rule really changed in one document's transcript.

    The corrected text no longer contains the original wording, so this is the only record of it — it feeds the
    "Słownik regionu" panel on /ner/:id (chapter-local counts, "before -> after").
    """

    __tablename__ = "transcript_correction_applications"
    __table_args__ = (Index("ix_transcript_correction_applications_document", "document_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("transcript_corrections.id", ondelete="SET NULL"))
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    replacement_text: Mapped[str] = mapped_column(Text, nullable=False)
    chapter_position: Mapped[int] = mapped_column(nullable=False, server_default=sa_text("0"))
    occurrences: Mapped[int] = mapped_column(nullable=False, server_default=sa_text("1"))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    applied_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class TranscriptSpellcheckMemory(Base):
    """What the reviewer decided about a word the spellcheck panel flagged (library/transcript_spellcheck_memory.py).

    ``accepted`` = the word was a speech-to-text slip and ``replacement`` is the approved spelling; ``rejected`` =
    the word is not a slip (a term, a name) and is skipped without a model call. ``author_key`` is the normalised
    channel (``Document.byline``), empty for documents without one. ``document_ids`` are the distinct documents
    that confirmed the pair: a pair confirmed in several documents is trusted and pre-ticked in the panel.
    """

    __tablename__ = "transcript_spellcheck_memory"
    __table_args__ = (
        CheckConstraint("decision IN ('accepted', 'rejected')", name="ck_transcript_spellcheck_memory_decision"),
        Index("uq_transcript_spellcheck_memory_key", "author_key", "original_key", "decision", "replacement_key",
              unique=True),
        Index("ix_transcript_spellcheck_memory_original", "original_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    author_key: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("''"))
    original_key: Mapped[str] = mapped_column(Text, nullable=False)
    original: Mapped[str] = mapped_column(Text, nullable=False)
    replacement: Mapped[str | None] = mapped_column(Text)
    replacement_key: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("''"))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(10), nullable=False)
    document_ids: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, server_default=sa_text("'[]'"),
    )
    times: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now(),
    )


class CleanupRule(Base):
    """Reguła usuwania linii z artykułu wraz z pochodzeniem i licznikiem trafień."""

    __tablename__ = "cleanup_rules"
    __table_args__ = (
        CheckConstraint("scope IN ('global', 'domain')", name="ck_cleanup_rules_scope"),
        CheckConstraint("match_type IN ('literal_line', 'contains', 'regex')", name="ck_cleanup_rules_match_type"),
        Index("ix_cleanup_rules_active_scope", "active", "scope"),
        Index("ix_cleanup_rules_domain", "domain"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(10), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(255))
    match_type: Mapped[str] = mapped_column(String(20), nullable=False)
    pattern: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    note: Mapped[str | None] = mapped_column(Text)
    source_removed_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_removed_lines.id", ondelete="SET NULL"),
    )
    created_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now(),
    )
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    last_hit_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)


class EmailFooterRule(Base):
    """One opt-in, exact trailing-footer rule per normalized sender address."""

    __tablename__ = "email_footer_rules"
    __table_args__ = (UniqueConstraint("sender_email", name="uq_email_footer_rules_sender_email"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sender_email: Mapped[str] = mapped_column(String(320), nullable=False)
    footer_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now(),
    )


class GeocodeCache(Base):
    """Cached geocoder response for one query string (NER stage 3).

    Negative results are cached too (resolved=False) so a name is never sent
    to the geocoder twice. resolved means the hit also passed the match-quality
    check in library/locationiq_client.py — rare Polish exonyms fuzzy-match to
    wrong places, so a bare HTTP 200 is not proof the place exists.
    """

    __tablename__ = "geocode_cache"

    id: Mapped[int] = mapped_column(primary_key=True)
    query: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Numeric(9, 6))
    lon: Mapped[float | None] = mapped_column(Numeric(9, 6))
    osm_class: Mapped[str | None] = mapped_column(String(50))
    osm_type: Mapped[str | None] = mapped_column(String(50))
    importance: Mapped[float | None] = mapped_column()
    raw: Mapped[dict | None] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=sa_text("'locationiq'"),
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"GeocodeCache(id={self.id!r}, query={self.query!r}, resolved={self.resolved!r})"


class DocumentReference(Base):
    """Footnote/reference extracted out of a book's text_md (library/references.py).

    OCR-ed books carry footnote lines inline where they fell on the scanned
    page — they interrupt reading and pollute NER/embeddings. Extraction is
    replace-per-document (derived data, like document_entities); the reader
    renders a per-chapter "Przypisy" section from these rows.
    """

    __tablename__ = "document_references"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    # 1-based, matches detect_chapters(); NULL = unassigned
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    # footnote number as printed ("18" — superscript markers are normalized to digits)
    marker: Mapped[str] = mapped_column(String(10), nullable=False)
    ref_text: Mapped[str] = mapped_column(Text, nullable=False)
    # first URL found in the footnote, normalized to an absolute https:// form
    url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentReference(id={self.id!r}, document_id={self.document_id!r}, "
            f"chapter={self.chapter_position!r}, marker={self.marker!r})"
        )


class RecipeIngredient(Base):
    """One product of one ingredient line of a recipe, derived by library/recipe_ingredients.py.

    ``source_hash`` covers all ingredient lines of the recipe: rows built from an older text are ignored.
    """

    __tablename__ = "recipe_ingredients"
    __table_args__ = (
        UniqueConstraint("document_id", "line_no", "item_no", name="uq_recipe_ingredients_line_item"),
        CheckConstraint("variant IN ('main', 'alternative', 'wege')", name="ck_recipe_ingredients_variant"),
        Index("idx_recipe_ingredients_name", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    line_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    item_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    quantity: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 3))
    quantity_max: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 3))
    unit: Mapped[str | None] = mapped_column(String(20))
    grams: Mapped[decimal.Decimal | None] = mapped_column(Numeric(10, 1))
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    variant: Mapped[str] = mapped_column(String(12), nullable=False, server_default=sa_text("'main'"))
    optional: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    review_reason: Mapped[str | None] = mapped_column(String(200))
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RecipeRating(Base):
    """What one household member thinks of a recipe: like / dislike and a comment (library/recipe_routes.py)."""

    __tablename__ = "recipe_ratings"
    __table_args__ = (UniqueConstraint("document_id", "user_id", name="uq_recipe_ratings_document_user"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    liked: Mapped[bool | None] = mapped_column(Boolean)
    comment: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class MealPlanEntry(Base):
    """A meal switched on in the weekly plan (library/meal_plan_routes.py); the recipe may still be empty."""

    __tablename__ = "meal_plan_entries"
    __table_args__ = (UniqueConstraint("date", "meal", name="uq_meal_plan_entries_date_meal"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    meal: Mapped[str] = mapped_column(String(30), nullable=False)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    portions: Mapped[decimal.Decimal] = mapped_column(Numeric(4, 2), nullable=False, server_default=sa_text("1"))
    wege: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))


class ShoppingItem(Base):
    """What the reader did with one product of a week's shopping list: ticked it, or added it by hand (``own``)."""

    __tablename__ = "shopping_items"
    __table_args__ = (UniqueConstraint("week", "name", name="uq_shopping_items_week_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    week: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    checked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    own: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))


class ShoppingDish(Base):
    """A recipe put on a week's shopping list without being planned for a day."""

    __tablename__ = "shopping_dishes"
    __table_args__ = (UniqueConstraint("week", "document_id", name="uq_shopping_dishes_week_document"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    week: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    portions: Mapped[decimal.Decimal] = mapped_column(Numeric(4, 2), nullable=False, server_default=sa_text("1"))
    wege: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))


class IngredientAlias(Base):
    """A product name the reader merged into another one."""

    __tablename__ = "ingredient_aliases"

    alias: Mapped[str] = mapped_column(String(200), primary_key=True)
    canonical: Mapped[str] = mapped_column(String(200), nullable=False)


class DocumentImage(Base):
    """Image belonging to a document, from one of two sources.

    ``url`` = external image belonging to a web article
    (``library/article_cleaner.py``). ``clean_article_text()`` replaces inline
    ``![alt](url)`` markdown images with ``[imgN]`` markers in ``text_md`` —
    the URL used to be discarded. This table keeps the image (and its
    adjacent caption/credit line, when present — attached via
    ``article_quality.photo_caption_candidates()``, the same classification
    used to score photo sourcing) so article_quality.py can score it without
    needing the image markup to still live inline in the text.

    ``storage_key`` = object in our own object storage (``library/storage.py``),
    used for images extracted from imported book PDFs
    (``library/book_pdf_import.py``). Exactly one of ``url``/``storage_key`` is
    required per row (``document_images_source_present`` CHECK constraint).

    Replace-per-document semantics (like document_entities), but the two
    sources are replaced independently — see
    ``library.document_images.replace_document_images()`` (url-sourced rows)
    vs. ``replace_storage_images()`` (storage_key-sourced rows).
    """

    __tablename__ = "document_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
    )
    # 0-based position of the [imgN] marker in the cleaned text
    position: Mapped[int | None] = mapped_column(SmallInteger)
    url: Mapped[str | None] = mapped_column(Text)
    storage_key: Mapped[str | None] = mapped_column(Text)
    # 1-based PDF page the image was extracted from (storage_key rows only)
    page_number: Mapped[int | None] = mapped_column(SmallInteger)
    # 1-based reader chapter position (detect_chapters()), storage_key rows only
    chapter_position: Mapped[int | None] = mapped_column(SmallInteger)
    alt_text: Mapped[str | None] = mapped_column(Text)
    caption_text: Mapped[str | None] = mapped_column(Text)
    recipe_match_prompt_version: Mapped[str | None] = mapped_column(String(64))
    # own_or_private_archive | agency | creative_commons | public_domain | stock |
    # illustrative | image_credit | other | image_description — see
    # article_quality.photo_caption_candidates() / PHOTO_SOURCE_PENALTY_WEIGHTS
    caption_category: Mapped[str | None] = mapped_column(String(30))
    is_stock_photo: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return f"DocumentImage(id={self.id!r}, document_id={self.document_id!r}, url={self.url!r})"


class CitedPublication(Base):
    """A canonical scholarly work cited by one or more documents."""

    __tablename__ = "cited_publications"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    journal: Mapped[str | None] = mapped_column(Text)
    publication_year: Mapped[int | None] = mapped_column(Integer)
    doi: Mapped[str | None] = mapped_column(Text)
    pmid: Mapped[str | None] = mapped_column(String(20))
    pmcid: Mapped[str | None] = mapped_column(String(30))
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )


class DocumentCitedPublication(Base):
    """Document-to-publication citation with grounded evidence."""

    __tablename__ = "document_cited_publications"
    __table_args__ = (UniqueConstraint("document_id", "publication_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    publication_id: Mapped[int] = mapped_column(
        ForeignKey("cited_publications.id", ondelete="CASCADE"), nullable=False,
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
    )
    raw_citation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_excerpt: Mapped[str | None] = mapped_column(Text)
    extraction_method: Mapped[str] = mapped_column(String(30), nullable=False)
    review_status: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default="auto_accepted",
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    publication: Mapped["CitedPublication"] = relationship(foreign_keys=[publication_id])
    chunk: Mapped["DocumentChunk | None"] = relationship(foreign_keys=[chunk_id])


class DocumentEvent(Base):
    """Dated event discussed in a document, extracted by timeline_events.py."""

    __tablename__ = "document_events"
    __table_args__ = (
        CheckConstraint(
            "date_precision IN ('day', 'month', 'year', 'decade', 'century', 'era', 'unknown')",
            name="ck_document_events_date_precision",
        ),
        Index("idx_document_events_document_sort_year", "document_id", "sort_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    event_date: Mapped[datetime.date | None] = mapped_column(Date)
    event_date_end: Mapped[datetime.date | None] = mapped_column(Date)
    date_precision: Mapped[str] = mapped_column(String(10), nullable=False)
    date_text: Mapped[str] = mapped_column(Text, nullable=False)
    sort_year: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_quote: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    # Set when the reader dismissed the proposal ("not an event"): hidden from the list and kept so that a new
    # detection does not bring the same passage back.
    ignored_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    # Set when the reader says the analysis is wrong ("Wymaga poprawki LLM"): the row waits for the
    # /lenie-event-fix skill and a new detection neither deletes nor duplicates it.
    review_requested_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    review_comment: Mapped[str | None] = mapped_column(Text)
    # What the model proposed and what the reader corrected, when the mark came from the registry form.
    review_details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentEvent(id={self.id!r}, document_id={self.document_id!r}, "
            f"chapter={self.chapter_position!r}, date_text={self.date_text!r})"
        )


class DocumentTimePeriod(Base):
    """Historical period a document (or one reader chapter) is about, classified by time_periods.py."""

    __tablename__ = "document_time_periods"
    __table_args__ = (
        CheckConstraint(
            "confidence IN ('high', 'medium', 'low')",
            name="ck_document_time_periods_confidence",
        ),
        Index("idx_document_time_periods_document_chapter", "document_id", "chapter_position"),
        Index("idx_document_time_periods_years", "subject_period_start_year", "subject_period_end_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    subject_period_label: Mapped[str] = mapped_column(String(100), nullable=False)
    subject_period_start_year: Mapped[int | None] = mapped_column(Integer)
    subject_period_end_year: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[str] = mapped_column(String(10), nullable=False, default="low", server_default="low")
    evidence: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentTimePeriod(id={self.id!r}, document_id={self.document_id!r}, "
            f"chapter={self.chapter_position!r}, subject_period_label={self.subject_period_label!r})"
        )


class DocumentTone(Base):
    """Emotional tone and language register of a document chapter, classified by tones.py."""

    __tablename__ = "document_tones"
    __table_args__ = (
        CheckConstraint(
            "sentiment IN ('pozytywne', 'negatywne', 'neutralne', 'mieszane')",
            name="ck_document_tones_sentiment",
        ),
        CheckConstraint(
            "intensity IN ('niska', 'średnia', 'wysoka')",
            name="ck_document_tones_intensity",
        ),
        Index("idx_document_tones_document_chapter", "document_id", "chapter_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    emotion: Mapped[str] = mapped_column(String(20), nullable=False)
    secondary_emotions: Mapped[str | None] = mapped_column(String(100))
    sentiment: Mapped[str] = mapped_column(String(10), nullable=False)
    intensity: Mapped[str] = mapped_column(String(10), nullable=False)
    registers: Mapped[str | None] = mapped_column(String(100))
    evidence: Mapped[str | None] = mapped_column(Text)
    # Tone of the chapter recomputed without its outlier passages (tone_spans.recompute_core_tone); NULL until asked.
    core_tone: Mapped[dict | None] = mapped_column(JSONB)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])


class DocumentToneSpan(Base):
    """A passage that stands out from its chapter's tone (``outlier``) or carries the substance (``key``).

    Found on request by ``library/tone_spans.py``; ``quote`` is verbatim text of the document. A reviewer settles
    each one (``proposed`` → ``confirmed`` / ``rejected``) and a settled passage survives a re-detection.
    """

    __tablename__ = "document_tone_spans"
    __table_args__ = (
        CheckConstraint("role IN ('outlier', 'key')", name="ck_document_tone_spans_role"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_document_tone_spans_status"),
        CheckConstraint(
            "importance IS NULL OR importance BETWEEN 1 AND 3", name="ck_document_tone_spans_importance",
        ),
        Index("idx_document_tone_spans_document_chapter", "document_id", "chapter_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    label: Mapped[str] = mapped_column(String(30), nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    importance: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="proposed")
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentTone(id={self.id!r}, document_id={self.document_id!r}, "
            f"chapter={self.chapter_position!r}, emotion={self.emotion!r})"
        )


@event.listens_for(DocumentTone, "before_update")
def _clear_edited_tone_prompt_version(_mapper, _connection, row: DocumentTone) -> None:
    attrs = inspect(row).attrs
    fields = ("emotion", "secondary_emotions", "sentiment", "intensity", "registers", "evidence")
    if any(attrs[field].history.has_changes() for field in fields):
        row.prompt_version = None


@event.listens_for(DocumentToneSpan, "before_update")
def _clear_edited_tone_span_prompt_version(_mapper, _connection, row: DocumentToneSpan) -> None:
    attrs = inspect(row).attrs
    if any(attrs[field].history.has_changes() for field in ("role", "label", "quote", "note", "importance")):
        row.prompt_version = None


class DocumentPrAnalysis(Base):
    """One completed on-request analysis of a public document."""

    __tablename__ = "document_pr_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reference_date: Mapped[datetime.date] = mapped_column(Date)
    reference_date_source: Mapped[str] = mapped_column(String(20))
    text_sha256: Mapped[str] = mapped_column(String(64))
    truncated: Mapped[bool] = mapped_column(Boolean)
    rejected_count: Mapped[int] = mapped_column(Integer)
    usage_log_id: Mapped[int | None] = mapped_column(Integer)


class DocumentPrSignal(Base):
    """A grounded signal and a reviewer's decision, linked to the analysis that produced it."""

    __tablename__ = "document_pr_signals"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('version_conflict', 'technique', 'absent_actor')", name="ck_document_pr_signals_kind",
        ),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_document_pr_signals_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("document_pr_analyses.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    code: Mapped[str | None] = mapped_column(String(40))
    quote: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(10), server_default="proposed")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentPersuasionAnalysis(Base):
    """One on-request analysis of persuasion techniques in a public document."""

    __tablename__ = "document_persuasion_analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    model: Mapped[str] = mapped_column(String(120))
    prompt_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    text_sha256: Mapped[str] = mapped_column(String(64))
    fragments: Mapped[int] = mapped_column(Integer)
    rejected_count: Mapped[int] = mapped_column(Integer)
    usage_log_ids: Mapped[list] = mapped_column(JSONB)


class DocumentPersuasionSignal(Base):
    """A quoted persuasion technique and the reviewer's decision about it."""

    __tablename__ = "document_persuasion_signals"
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected', 'borderline')",
                        name="ck_document_persuasion_signals_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(
        ForeignKey("document_persuasion_analyses.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    quote: Mapped[str] = mapped_column(Text)
    signal_phrase: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(10), server_default="proposed")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlQuestion(Base):
    """Control question managed in the database, optionally seeded from Obsidian.

    The category is stored as source_file. Imports skip existing categories by default.
    """

    __tablename__ = "control_questions"
    __table_args__ = (
        Index("idx_control_questions_source_file", "source_file"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_file: Mapped[str] = mapped_column(String(255), nullable=False)
    section_header: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[str | None] = mapped_column(String(255))
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"ControlQuestion(id={self.id!r}, section_header={self.section_header!r})"


class DocumentControlAnswer(Base):
    """Control question a document answers, selected by library/control_question_selection.py.

    question_header/tags are a snapshot taken at selection time (not just the
    question_id FK) so a later re-import of the question bank never silently
    invalidates historical answers — same pattern as
    DocumentInformationSource.raw_mention.
    """

    __tablename__ = "document_control_answers"
    __table_args__ = (
        Index("idx_document_control_answers_document_chapter", "document_id", "chapter_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    question_id: Mapped[int | None] = mapped_column(
        ForeignKey("control_questions.id", ondelete="SET NULL"),
    )
    question_header: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[str | None] = mapped_column(String(255))
    answer_summary: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentControlAnswer(id={self.id!r}, document_id={self.document_id!r}, "
            f"question_header={self.question_header!r})"
        )


class DocumentAnalysisJob(Base):
    """Persistent queue entry for document chunk analysis.

    The job outlives browser navigation and backend restarts. A single backend
    worker claims queued rows and writes progress/result back to PostgreSQL.
    """

    __tablename__ = "document_analysis_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')",
            name="ck_document_analysis_jobs_status",
        ),
        Index("idx_document_analysis_jobs_document_created", "document_id", "created_at"),
        Index("idx_document_analysis_jobs_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="SET NULL"),
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False)
    progress: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    chunk_count: Mapped[int | None] = mapped_column(Integer)
    ad_count: Mapped[int | None] = mapped_column(Integer)
    topic_section_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    started_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    run: Mapped["DocumentAnalysisRun | None"] = relationship(foreign_keys=[run_id])


class InfraGeometry(Base):
    """Cached Overpass API lookup for linear infrastructure (pipelines) by name.

    Same philosophy as GeocodeCache: one live call ever per distinct query
    string, negative results cached too (resolved=False). geojson holds a
    simplified GeoJSON MultiLineString rendered as polylines on the reader
    map. Populated by library/overpass_client.py during entity refresh.
    """

    __tablename__ = "infra_geometries"

    id: Mapped[int] = mapped_column(primary_key=True)
    query: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # kind: 'pipeline' (future: power_line, ...)
    kind: Mapped[str | None] = mapped_column(String(30))
    # substance: gas | oil | ... (OSM tag of the matched pipeline)
    substance: Mapped[str | None] = mapped_column(String(30))
    name: Mapped[str | None] = mapped_column(Text)
    wikidata_qid: Mapped[str | None] = mapped_column(String(20))
    geojson: Mapped[dict | None] = mapped_column(JSONB)
    provider: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=sa_text("'overpass'"),
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"InfraGeometry(id={self.id!r}, query={self.query!r}, resolved={self.resolved!r})"


class Facility(Base):
    """Canonical physical facility, distinct from a settlement and its operator.

    ``latitude``/``longitude`` are deliberately stored on the facility as the
    stable geographic identity used by proximity queries.  ``geocode_id`` is
    retained as provenance for the first place-resolution result; it must not
    be mistaken for the facility itself (a power plant and its town can have
    different coordinates).
    """

    __tablename__ = "facilities"
    __table_args__ = (
        UniqueConstraint("canonical_name", "facility_type", "place_name", name="uq_facilities_identity"),
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="ck_facilities_latitude"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="ck_facilities_longitude"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    # Controlled by facility_service.FACILITY_PATTERNS, e.g. nuclear_power_plant.
    facility_type: Mapped[str] = mapped_column(String(50), nullable=False)
    place_name: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    # Spatial source of truth for radius/nearest-neighbour queries.  lat/lon
    # stay denormalised for compact JSON responses and simple form editing.
    location: Mapped[object | None] = mapped_column(GeographyPoint())
    geocode_id: Mapped[int | None] = mapped_column(ForeignKey("geocode_cache.id", ondelete="SET NULL"))
    wikidata_qid: Mapped[str | None] = mapped_column(String(20), unique=True)
    # Curated profile fields.  Unlike the generated document mention, these
    # describe the real-world object and may be safely reused across documents.
    description: Mapped[str | None] = mapped_column(Text)
    operator_name: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    # Alternative names and inflected surface forms used for reader matching.
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    geocode: Mapped["GeocodeCache | None"] = relationship(foreign_keys=[geocode_id])


class PlaceProfile(Base):
    """Curated, cross-document profile of a place: its Wikipedia article and alternative names.

    Places themselves stay per-document ``document_entities`` rows; a profile is looked up by the
    case-folded ``name_key`` of the entity text (or one of ``aliases``), so one entry covers every
    document that mentions the place under that name. See library/place_registry.py.
    """

    __tablename__ = "place_profiles"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    wikipedia_url: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class DocumentFacility(Base):
    """A rule-detected facility mention in one document.

    The link is derived data and is replaced with each NER refresh.  A future
    external resolver can upgrade ``confidence`` and attach exact coordinates
    without changing the raw mention or document evidence.
    """

    __tablename__ = "document_facilities"
    __table_args__ = (UniqueConstraint("document_id", "facility_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id", ondelete="CASCADE"), nullable=False)
    place_entity_id: Mapped[int | None] = mapped_column(ForeignKey("document_entities.id", ondelete="SET NULL"))
    raw_mention: Mapped[str] = mapped_column(Text, nullable=False)
    mention_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    confidence: Mapped[str] = mapped_column(String(30), nullable=False, server_default="rule_candidate")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    facility: Mapped["Facility"] = relationship(foreign_keys=[facility_id])


class DocumentEntity(Base):
    """Raw NER entity (person/place mention) detected in a document.

    MVP of docs/ner-integration-plan.md: aggregated mentions from the NER
    microservice (ner_service/, via library/ner_client.py), no disambiguation.
    Rows are derived data — refreshing a document's entities replaces them
    (library/entity_service.py). geocode_id links place entities to the
    geocoder verdict (stage 3, library/place_verification.py); NULL = not
    checked yet.
    """

    __tablename__ = "document_entities"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    __table_args__ = (UniqueConstraint("document_id", "entity_type", "entity_text"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    place_verification_status: Mapped[str | None] = mapped_column(String(20))
    place_review_reason: Mapped[str | None] = mapped_column(String(100))
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    # entity_type: persName | orgName | geogName | placeName
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # entity_text: base form of the mention (lemma when available)
    entity_text: Mapped[str] = mapped_column(Text, nullable=False)
    mention_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    scoped_mentions: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    # Model evidence for counted mentions and entity-level context decisions.
    prompt_evidence: Mapped[list[dict] | None] = mapped_column(JSON().with_variant(JSONB(none_as_null=True), "postgresql"))
    # variants: distinct surface forms seen in the text ("Kijów", "Kijowa") —
    # lets the chapter-scoped entity filter match regardless of Polish
    # inflection. Empty = row predates the column (refilled on next refresh).
    variants: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=sa_text("'{}'"),
    )
    geocode_id: Mapped[int | None] = mapped_column(
        ForeignKey("geocode_cache.id", ondelete="SET NULL"),
    )
    # source: 'ner' (default, refresh_document_entities() may replace) | 'manual'
    # (survives refresh — set by merge_document_entities())
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'ner'"))
    # relevance: manual relation to the document topic (central | related | figurative)
    relevance: Mapped[str] = mapped_column(String(12), nullable=False, server_default=sa_text("'central'"))
    # description: reviewer-approved text (only eventName entities use it so far)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    geocode: Mapped["GeocodeCache | None"] = relationship(foreign_keys=[geocode_id])

    def __repr__(self) -> str:
        return (
            f"DocumentEntity(id={self.id!r}, document_id={self.document_id!r}, "
            f"entity_type={self.entity_type!r}, entity_text={self.entity_text!r})"
        )


class EntityReviewDecision(Base):
    """Immutable audit trail for human decisions about detected entities."""

    __tablename__ = "entity_review_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
    )
    document_entity_id: Mapped[int | None] = mapped_column(BigInteger)
    document_person_id: Mapped[int | None] = mapped_column(BigInteger)
    person_id: Mapped[int | None] = mapped_column(BigInteger)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_text: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(50))
    comment: Mapped[str | None] = mapped_column(Text)
    original_confidence: Mapped[str | None] = mapped_column(String(30))
    replacement_person_id: Mapped[int | None] = mapped_column(BigInteger)
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document | None"] = relationship(foreign_keys=[document_id])


class NerContextClassification(Base):
    """LLM verdict for an ambiguous NER candidate (persName or geogName/placeName)."""

    __tablename__ = "ner_context_classifications"

    prompt_version: Mapped[str | None] = mapped_column(String(64))
    confirmation_prompt_version: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
    )
    # entity_type: persName (library/person_context_classifier.py) or
    # geogName/placeName (library/place_context_classifier.py)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'persName'"))
    entity_text: Mapped[str] = mapped_column(Text, nullable=False)
    predicted_class: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[str] = mapped_column(String(10), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    context_excerpt: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    dropped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document | None"] = relationship(foreign_keys=[document_id])


class NerTemporalCandidate(Base):
    """Raw date/time mention detected by NER before timeline interpretation."""

    __tablename__ = "ner_temporal_candidates"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(10), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    lemma: Mapped[str | None] = mapped_column(Text)
    char_start: Mapped[int | None] = mapped_column(Integer)
    context_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])


class NerExclusion(Base):
    """NER false-positive suppression (exclusion dictionary).

    Applied at entity-refresh time (library/entity_service.py) so a recurring
    NER mistake — "Taliban" as a person, an STT artifact like "Starling" — is
    dropped before it lands in document_entities (and therefore never reaches
    person resolution or place verification). scope='author' limits the rule
    to documents by one author (e.g. a podcast channel whose STT keeps
    producing the same artifact); scope='document' limits it to one document
    (document_id); entity_type='*' matches all entity types.
    Matching is case-insensitive on the aggregated entity base form.
    """

    __tablename__ = "ner_exclusions"

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_text: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'*'"))
    scope: Mapped[str] = mapped_column(String(10), nullable=False, server_default=sa_text("'global'"))
    author: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"NerExclusion(id={self.id!r}, entity_text={self.entity_text!r}, "
            f"entity_type={self.entity_type!r}, scope={self.scope!r}, author={self.author!r})"
        )


class NerGazetteerEntry(Base):
    """Database-backed addition to a curated NER gazetteer list (ADR-029).

    The lists in code (city_gazetteer._CITY_DATA, geocode_aliases.GEOCODE_ALIASES) stay the
    seed; rows here only extend them, so adding "Luizjana" needs no code change or deploy.
    kind='city' carries ``patterns`` (stem DSL of city_gazetteer); kind='geocode_alias'
    carries ``geocode_alias`` (the English/OSM query retried for ``name_pl``). Read through
    library/ner_gazetteer_store.py (short TTL cache, DB failures never break NER).
    """

    __tablename__ = "ner_gazetteer_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    name_pl: Mapped[str] = mapped_column(Text, nullable=False)
    patterns: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    geocode_alias: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[int | None] = mapped_column()
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return f"NerGazetteerEntry(id={self.id!r}, kind={self.kind!r}, name_pl={self.name_pl!r})"


class NerChannelGlossaryEntry(Base):
    """Names expected on one channel, used to repair speech-to-text slips before NER.

    Applied at entity-refresh time (library/ner_channel_glossary.py) to a COPY of the text
    handed to the NER service; the stored transcript is never changed. ``author`` is matched
    against Document.byline. ``aliases`` are exact phrases replaced by ``canonical_name``
    ("He H" -> "Pete Hegseth"); with ``fuzzy`` a capitalized word that sounds like the last word of
    ``canonical_name`` ("Hekset", "Hexeta") is replaced by that word. ``intentional_aliases`` marks aliases the
    author says on purpose (a YouTube euphemism): transcript spellcheck then leaves them alone.
    """

    __tablename__ = "ner_channel_glossary"

    id: Mapped[int] = mapped_column(primary_key=True)
    author: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    fuzzy: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    intentional_aliases: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return f"NerChannelGlossaryEntry(id={self.id!r}, author={self.author!r}, canonical_name={self.canonical_name!r})"


class NerGlossaryApplication(Base):
    """Audit row: a glossary replacement that fired while refreshing one document's entities."""

    __tablename__ = "ner_glossary_applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    glossary_id: Mapped[int | None] = mapped_column(ForeignKey("ner_channel_glossary.id", ondelete="SET NULL"))
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    replacement_text: Mapped[str] = mapped_column(Text, nullable=False)
    occurrences: Mapped[int] = mapped_column(nullable=False, server_default=sa_text("1"))
    applied_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class NerCorrection(Base):
    """Human-curated NER correction dictionary (Faza 6, tmp/plan-ner-multiword-place-display-names.md).

    Mirrors NerExclusion's scope/entity_type/author shape but corrects an
    entity instead of dropping it — applied at entity-refresh time
    (library/ner_corrections.py), right after ner_exclusions, before
    person/org registry resolution. match_lemma matches the (spaCy-
    deterministic) lemma ner_client.py computed, not a specific surface
    form or the already-resolved display text — one approved correction
    then generalizes to every future document whose NER run produces the
    same mangled lemma, without needing a fresh approval per inflected
    form. reason/approved_by are the "why" half of the decision log; every
    actual application is separately recorded in NerCorrectionApplication
    (the "where/when" half).
    """

    __tablename__ = "ner_corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    match_lemma: Mapped[str] = mapped_column(Text, nullable=False)
    match_entity_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'*'"))
    corrected_text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_entity_type: Mapped[str | None] = mapped_column(String(20))
    scope: Mapped[str] = mapped_column(String(10), nullable=False, server_default=sa_text("'global'"))
    author: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[str] = mapped_column(Text, nullable=False)
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"NerCorrection(id={self.id!r}, match_lemma={self.match_lemma!r}, "
            f"corrected_text={self.corrected_text!r}, scope={self.scope!r})"
        )


class NerCorrectionApplication(Base):
    """Immutable audit record: one row per time a NerCorrection rule actually fired.

    correction_id is ON DELETE SET NULL so history survives a later rule
    deletion (the "immutable audit record" convention already used by
    DocumentRelationshipRemoval).
    """

    __tablename__ = "ner_correction_applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    correction_id: Mapped[int | None] = mapped_column(ForeignKey("ner_corrections.id", ondelete="SET NULL"))
    entity_type_before: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_text_before: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type_after: Mapped[str] = mapped_column(String(20), nullable=False)
    entity_text_after: Mapped[str] = mapped_column(Text, nullable=False)
    applied_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    correction: Mapped["NerCorrection | None"] = relationship(foreign_keys=[correction_id])

    def __repr__(self) -> str:
        return (
            f"NerCorrectionApplication(id={self.id!r}, document_id={self.document_id!r}, "
            f"entity_text_before={self.entity_text_before!r}, entity_text_after={self.entity_text_after!r})"
        )


class Person(Base):
    """Canonical person entity — one row per real person (NER stage 4).

    A relational model instead of tags because two people can share a name and
    one person appears under many spelling variants. wikidata_qid is NULL for
    people without a Wikidata entry (local/less-known figures). See
    docs/adr/adr-037-person-registry-dedicated-tables.md.
    """

    __tablename__ = "persons"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, server_default=func.gen_random_uuid(),
    )
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    wikidata_qid: Mapped[str | None] = mapped_column(String(20), unique=True)
    # Wikipedia article about the person (https://<lang>.wikipedia.org/wiki/...); filled from the Wikidata sitelinks.
    wikipedia_url: Mapped[str | None] = mapped_column(Text)
    # "1946", "1946-06" or "1946-06-14" ("-0100" = BCE), see library/person_life_dates.py; NULL = unknown / alive
    birth_date: Mapped[str | None] = mapped_column(String(12))
    death_date: Mapped[str | None] = mapped_column(String(12))
    # short description: tooltip on every mention in the reader
    description: Mapped[str | None] = mapped_column(Text)
    # long description: shown only on the person page (/persons/:id)
    long_description: Mapped[str | None] = mapped_column(Text)
    # external pages about the person: [{"url": "https://…", "label": "Wikipedia"}]
    links: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    # 'public' = a public figure the user follows (a course author, a channel host...); NULL = an ordinary NER person.
    kind: Mapped[str | None] = mapped_column(String(20))
    # What the person is known for ("autor kursu", "podcaster", "pisarz"); free text.
    role: Mapped[str | None] = mapped_column(String(100))
    # Vault-relative path of the Obsidian note about the person.
    obsidian_note_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    aliases: Mapped[list["PersonAlias"]] = relationship(
        back_populates="person", cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"Person(id={self.id!r}, canonical_name={self.canonical_name!r}, wikidata_qid={self.wikidata_qid!r})"


class PersonAlias(Base):
    """Spelling variant of a person's name seen in articles (inflection, initials)."""

    __tablename__ = "person_aliases"
    __table_args__ = (UniqueConstraint("person_id", "alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), nullable=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)

    person: Mapped["Person"] = relationship(back_populates="aliases")

    def __repr__(self) -> str:
        return f"PersonAlias(id={self.id!r}, person_id={self.person_id!r}, alias={self.alias!r})"


class DocumentPerson(Base):
    """Document<->person link (M:N) with extraction metadata (NER stage 4).

    confidence: wikidata_matched (Wikidata human entity + LLM context match)
              | alias_matched    (existing alias/canonical name matched)
              | manual_review    (new/uncertain person — review queue)
              | manual_confirmed (human approved a manual_review row)
    """

    __tablename__ = "document_persons"
    __table_args__ = (UniqueConstraint("document_id", "person_id"),)

    prompt_version: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    person_id: Mapped[int] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE"), nullable=False,
    )
    raw_mention: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False, server_default="mentioned")
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    bio_review_status: Mapped[str | None] = mapped_column(String(30))
    bio_review_result: Mapped[dict | None] = mapped_column(JSONB)
    bio_reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    person: Mapped["Person"] = relationship(foreign_keys=[person_id])

    def __repr__(self) -> str:
        return (
            f"DocumentPerson(id={self.id!r}, document_id={self.document_id!r}, "
            f"person_id={self.person_id!r}, confidence={self.confidence!r})"
        )


class InformationSource(Base):
    """Canonical publisher/reporting/data source mentioned by documents.

    This is intentionally separate from ``DiscoverySource``: DiscoverySource records how the
    user discovered a document, while InformationSource records where claims
    or reporting contained in the document originated.
    """

    __tablename__ = "information_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    source_type: Mapped[str | None] = mapped_column(String(30))
    domain: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    # Set only when this source IS an organization mentioned via NER (orgName).
    # NULL for URL-domain publisher entries and LLM-extracted sources that
    # never resolved through the organizations registry — see
    # docs/adr/adr-038-organization-registry-global-aliases.md.
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), unique=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    aliases: Mapped[list["InformationSourceAlias"]] = relationship(
        back_populates="source", cascade="all, delete-orphan",
    )
    organization: Mapped["Organization | None"] = relationship(foreign_keys=[organization_id])


class InformationSourceAlias(Base):
    """Observed alternate name, e.g. WSJ for The Wall Street Journal."""

    __tablename__ = "information_source_aliases"
    __table_args__ = (UniqueConstraint("source_id", "alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("information_sources.id", ondelete="CASCADE"), nullable=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)

    source: Mapped["InformationSource"] = relationship(back_populates="aliases")


class DocumentInformationSource(Base):
    """Document-to-information-source provenance with role and evidence."""

    __tablename__ = "document_information_sources"
    __table_args__ = (UniqueConstraint("document_id", "source_id", "role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("information_sources.id", ondelete="CASCADE"), nullable=False,
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    raw_mention: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    evidence_excerpt: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[int | None] = mapped_column(Integer)
    extraction_method: Mapped[str] = mapped_column(String(30), nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    review_status: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default="auto_accepted",
    )
    # How the document attributes this source: anonymous / official / leaked_document / unspecified
    # (library/source_attribution.py). NULL = not evaluated yet. ``attribution_counts`` is the number of
    # mentions per label, ``attribution_method`` is rule / llm / manual (a manual value is never recomputed).
    attribution: Mapped[str | None] = mapped_column(String(20))
    attribution_counts: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    attribution_method: Mapped[str | None] = mapped_column(String(10))
    attribution_prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    source: Mapped["InformationSource"] = relationship(foreign_keys=[source_id])


class OrganizationType(Base):
    """Dictionary of organization types (country, company, special_unit, ...); see organization_type_store.py."""

    __tablename__ = "organization_types"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100", default=100)


class Organization(Base):
    """Canonical organization entity — one row per real organization (orgName NER).

    Analogous to Person, but deliberately simpler: no Wikidata/LLM
    disambiguation, no fuzzy auto-merge (docs/adr/adr-038-organization-registry-global-aliases.md).
    canonical_name is intentionally not unique — two different organizations
    could share a display name; disambiguation is out of scope for now.
    """

    __tablename__ = "organizations"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, server_default=func.gen_random_uuid(),
    )
    canonical_name: Mapped[str] = mapped_column(Text, nullable=False)
    # Code of a row of ``organization_types`` (nullable FK, RESTRICT: a used type cannot be deleted).
    organization_type: Mapped[str | None] = mapped_column(
        String(30), ForeignKey("organization_types.code", ondelete="RESTRICT"), index=True,
    )
    description: Mapped[str | None] = mapped_column(Text)
    # Headquarters: free-text address plus its geocoded point (geocode_cache,
    # see library/organization_location.py). Coordinates may also be set by hand.
    headquarters_address: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    website: Mapped[str | None] = mapped_column(Text)
    # Wikipedia article about the organization (https://<lang>.wikipedia.org/wiki/...); entered by hand.
    wikipedia_url: Mapped[str | None] = mapped_column(Text)
    # External pages about the organization: [{"url": "https://…", "label": "Wikipedia"}] (same shape as Person.links).
    links: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    # Vault-relative path of the Obsidian note describing the organization.
    obsidian_note_path: Mapped[str | None] = mapped_column(Text)
    # Partial ISO dates ("1921", "1921-03", "1921-03-18"), see library/partial_date.py.
    founded_on: Mapped[str | None] = mapped_column(String(10))
    dissolved_on: Mapped[str | None] = mapped_column(String(10))
    # The imported obsidian_note Document holding the full note; wins over the path,
    # which only names the vault file and means nothing once notes live in Lenie alone.
    primary_note_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    aliases: Mapped[list["OrganizationAlias"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan",
    )
    ambiguous_aliases: Mapped[list["OrganizationAmbiguousAlias"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan",
    )

    identifiers: Mapped[list["OrganizationIdentifier"]] = relationship(
        back_populates="organization", cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"Organization(id={self.id!r}, canonical_name={self.canonical_name!r})"


class OrganizationIdentifier(Base):
    """Normalized registry number, globally unique within a country/type namespace."""

    __tablename__ = "organization_identifiers"
    __table_args__ = (UniqueConstraint("country_code", "identifier_type", "value",
                                      name="uq_organization_identifiers_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    identifier_type: Mapped[str] = mapped_column(String(30), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    organization: Mapped["Organization"] = relationship(back_populates="identifiers")


class OrganizationRelation(Base):
    """Registry evidence; only explicit user actions persist a subject link."""

    __tablename__ = "organization_relations"
    __table_args__ = (
        Index("uq_org_relation_dated", "organization_id", "role", "source", "subject_key", "valid_from",
              unique=True, postgresql_where=sa_text("valid_from IS NOT NULL"),
              sqlite_where=sa_text("valid_from IS NOT NULL")),
        Index("uq_org_relation_undated", "organization_id", "role", "source", "subject_key",
              unique=True, postgresql_where=sa_text("valid_from IS NULL"),
              sqlite_where=sa_text("valid_from IS NULL")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"))
    related_organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), index=True)
    link_rejected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"), default=False)
    subject_name: Mapped[str] = mapped_column(Text)
    subject_krs: Mapped[str | None] = mapped_column(String(10), index=True)
    subject_key: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(30))
    details: Mapped[str | None] = mapped_column(Text)
    valid_from: Mapped[datetime.date | None] = mapped_column(Date)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(10))
    source_url: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class OrganizationCountry(Base):
    """Country an organization is tied to, with the kind of tie.

    country_slug follows the ``kraj-<slug>`` tag convention
    (library/country_gazetteer.py). relation: based_in | operates_in |
    linked_to — one organization can hold several rows, even for one country
    (e.g. based in and operating in it).
    """

    __tablename__ = "organization_countries"
    __table_args__ = (UniqueConstraint("organization_id", "country_slug", "relation"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    country_slug: Mapped[str] = mapped_column(String(80), nullable=False)
    relation: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return (f"OrganizationCountry(id={self.id!r}, organization_id={self.organization_id!r}, "
                f"country_slug={self.country_slug!r}, relation={self.relation!r})")


class OrganizationAlias(Base):
    """Spelling variant of an organization's name seen in articles.

    normalized_alias is globally unique (unlike PersonAlias/InformationSourceAlias,
    which are unique only per-owner) — a name-merge decision must apply the same
    way to every future document, so one alias can never point at two different
    organizations (docs/adr/adr-038-organization-registry-global-aliases.md, decision 2).
    """

    __tablename__ = "organization_aliases"
    __table_args__ = (UniqueConstraint("normalized_alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_alias: Mapped[str] = mapped_column(Text, nullable=False)
    # alias_kind: inflection | abbreviation | former_name | manual | ner_observed
    alias_kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ner_observed")
    # created_by: manual | migration | ner
    created_by: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ner")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    organization: Mapped["Organization"] = relationship(back_populates="aliases")

    def __repr__(self) -> str:
        return f"OrganizationAlias(id={self.id!r}, organization_id={self.organization_id!r}, alias={self.alias!r})"


class OrganizationAmbiguousAlias(Base):
    """One possible meaning of a context-dependent organization abbreviation.

    Unlike ``OrganizationAlias``, an ambiguous alias is deliberately *not*
    globally unique: the same abbreviation (for example ``SAF``) may refer to
    several organizations. It is candidate data for a document-context rule or
    an LLM decision, never an automatic global name-resolution rule.
    """

    __tablename__ = "organization_ambiguous_aliases"
    __table_args__ = (UniqueConstraint("organization_id", "normalized_alias"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_alias: Mapped[str] = mapped_column(Text, nullable=False)
    # A compact cue supplied to a resolver, e.g. a country/domain distinction.
    context_hint: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(10))
    # approved | needs_review | retired
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="approved")
    created_by: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    organization: Mapped["Organization"] = relationship(back_populates="ambiguous_aliases")

    def __repr__(self) -> str:
        return (
            "OrganizationAmbiguousAlias("
            f"id={self.id!r}, organization_id={self.organization_id!r}, alias={self.alias!r})"
        )


class DocumentOrganization(Base):
    """Document<->organization link (M:N).

    A pure link, mirroring DocumentPerson — mention_count/variants stay in
    DocumentEntity, not duplicated here (docs/adr/adr-038-organization-registry-global-aliases.md,
    point 2 of the review).
    """

    __tablename__ = "document_organizations"
    __table_args__ = (UniqueConstraint("document_id", "organization_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False,
    )
    document_entity_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_entities.id", ondelete="SET NULL"),
    )
    # confidence: alias_matched | canonical_matched | manual_confirmed | needs_review
    confidence: Mapped[str] = mapped_column(String(20), nullable=False)
    # Only an explicit human approval protects a link from a later NER refresh.
    review_status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="auto_accepted")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])
    organization: Mapped["Organization"] = relationship(foreign_keys=[organization_id])

    def __repr__(self) -> str:
        return (
            f"DocumentOrganization(id={self.id!r}, document_id={self.document_id!r}, "
            f"organization_id={self.organization_id!r})"
        )


class DocumentRelationshipRemoval(Base):
    """Immutable audit record for derived links removed during a refresh."""

    __tablename__ = "document_relationship_removals"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    relation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    original_row_id: Mapped[int | None] = mapped_column(BigInteger)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    removal_reason: Mapped[str] = mapped_column(String(80), nullable=False)
    removed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])


class DocumentSourceRelationship(Base):
    """A reviewer decision about a grounded information-provenance relation."""

    __tablename__ = "document_source_relationships"
    __table_args__ = (UniqueConstraint("document_id", "subject_name", "predicate", "object_name", "evidence_excerpt"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    chunk_id: Mapped[int | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="SET NULL"))
    subject_name: Mapped[str] = mapped_column(Text, nullable=False)
    predicate: Mapped[str] = mapped_column(String(40), nullable=False)
    object_name: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="proposed")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    document: Mapped["Document"] = relationship(foreign_keys=[document_id])


class DocumentLink(Base):
    """A typed, directed relation between two library documents.

    Example: a LinkedIn post (``from``) ``discusses`` the GitHub repo it is
    about (``to``). Stored once per (from, to, relation); the reader shows it
    from both endpoints with side-specific phrasing (see
    ``library/document_links_service.RELATIONS``). ``status`` is ``confirmed``
    for a link a human created and ``proposed`` for one the URL-mention
    detector suggested (``detection_method='url_mention'``) — a proposed link
    needs a one-click accept before it counts.
    """

    __tablename__ = "document_links"
    __table_args__ = (
        CheckConstraint("from_document_id <> to_document_id", name="ck_document_links_distinct"),
        UniqueConstraint("from_document_id", "to_document_id", "relation", name="uq_document_links_edge"),
        Index("idx_document_links_from", "from_document_id", "status"),
        Index("idx_document_links_to", "to_document_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    from_document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    to_document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    relation: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    detection_method: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    from_document: Mapped["Document"] = relationship(foreign_keys=[from_document_id])
    to_document: Mapped["Document"] = relationship(foreign_keys=[to_document_id])

    def __repr__(self) -> str:
        return (
            f"DocumentLink(id={self.id!r}, from={self.from_document_id!r}, "
            f"to={self.to_document_id!r}, relation={self.relation!r}, status={self.status!r})"
        )


class ProjectCard(Base):
    """A hands-on project card (e.g. a "Robotyka – 100 projektów" toy build).

    A card is a structured record, not a long text: age range, duration,
    difficulty and the material/step lists are queryable so the library can be
    filtered by the child's age. Identified by ``(series, number)`` so
    re-importing the source file updates the same row. Structured list fields
    (materials, tools, steps, ...) are JSONB; see ``library/project_cards.py``.
    """

    __tablename__ = "project_cards"
    __table_args__ = (
        UniqueConstraint("series", "number", name="uq_project_cards_series_number"),
        CheckConstraint("difficulty BETWEEN 1 AND 3", name="ck_project_cards_difficulty"),
        CheckConstraint("age_min IS NULL OR age_max IS NULL OR age_min <= age_max", name="ck_project_cards_age_range"),
        Index("idx_project_cards_age", "age_min", "age_max"),
        Index("idx_project_cards_group", "group_name"),
        Index("idx_project_cards_kind", "kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    series: Mapped[str] = mapped_column(String(100), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str | None] = mapped_column(Text)
    group_name: Mapped[str | None] = mapped_column(String(100))
    tagline: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    mechanism: Mapped[str | None] = mapped_column(Text)
    how_it_works: Mapped[str | None] = mapped_column(Text)
    age_min: Mapped[int | None] = mapped_column(SmallInteger)
    age_max: Mapped[int | None] = mapped_column(SmallInteger)
    time_min: Mapped[int | None] = mapped_column(Integer)
    time_max: Mapped[int | None] = mapped_column(Integer)
    difficulty: Mapped[int | None] = mapped_column(SmallInteger)
    needs_adult: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    materials: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    tools: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    troubleshooting: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    variants: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    safety: Mapped[str | None] = mapped_column(Text)
    what_child_does: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    what_adult_does: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    safety_checklist: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    illustration_svg: Mapped[str | None] = mapped_column(Text)
    source_pdf_key: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[int | None] = mapped_column(SmallInteger)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="project")
    sections: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    review_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="imported")
    review_notes: Mapped[str | None] = mapped_column(Text)
    import_flags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    source_file: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"ProjectCard(id={self.id!r}, series={self.series!r}, number={self.number!r}, title={self.title!r})"


class User(Base):
    """Reader identity (household trust model).

    x-api-key stays the app-level auth; the x-user-id header only says WHO is
    reading — no passwords. Owns reading progress and document notes.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    display_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, username={self.username!r})"


class UserReadingProgress(Base):
    """Per-(user, document) reading position for the /read/:id reader.

    Chapter positions are 1-based and match GET /document/<id>/chapters
    (computed on the fly from text_md — independent of analysis runs).
    Renormalizing a book may shift positions; current_chapter_title is a
    snapshot that lets the UI notice the mismatch.
    """

    __tablename__ = "user_reading_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "document_id", name="uq_reading_progress_user_document"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    current_chapter: Mapped[int] = mapped_column(Integer, nullable=False)
    current_chapter_title: Mapped[str | None] = mapped_column(String(500))
    read_chapters: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=sa_text("'{}'"),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    user: Mapped["User"] = relationship(foreign_keys=[user_id])
    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"UserReadingProgress(user_id={self.user_id!r}, document_id={self.document_id!r}, "
            f"current_chapter={self.current_chapter!r})"
        )


class UserDocumentNote(Base):
    """User note/reaction anchored to a document fragment.

    Anchored by exact quote + surrounding context (W3C TextQuoteSelector
    style) at the DOCUMENT level so the note survives analysis-run deletion;
    run_id/chunk_id are convenience links only (SET NULL). chapter_position
    is a hint where to re-anchor. stance: agree | disagree | neutral | NULL.
    """

    __tablename__ = "user_document_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
    )
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    anchor_quote: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_prefix: Mapped[str | None] = mapped_column(String(100))
    anchor_suffix: Mapped[str | None] = mapped_column(String(100))
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="SET NULL"),
    )
    chunk_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"),
    )
    note_text: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(80)), nullable=False, server_default=sa_text("'{}'"),
    )
    stance: Mapped[str | None] = mapped_column(String(10))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    user: Mapped["User"] = relationship(foreign_keys=[user_id])
    document: Mapped["Document"] = relationship(foreign_keys=[document_id])

    def __repr__(self) -> str:
        return (
            f"UserDocumentNote(id={self.id!r}, user_id={self.user_id!r}, "
            f"document_id={self.document_id!r}, chapter_position={self.chapter_position!r})"
        )


class ApiKey(Base):
    """API key: service account (kind=service) or per-user key (kind=user).

    Only the SHA-256 hash of the plaintext key is stored; the plaintext is
    returned once at creation. kind=user keys carry the reader identity
    (user_id), replacing the x-user-id header. key_prefix keeps the first
    characters of the plaintext for recognizing keys without revealing them.
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("TRUE"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    last_used_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    # Temporary keys (e.g. an agent session): NULL = never expires. Naive local
    # time, like created_at/last_used_at. Checked in library/auth.py.
    expires_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)

    user: Mapped["User | None"] = relationship(foreign_keys=[user_id])

    def __repr__(self) -> str:
        return f"ApiKey(id={self.id!r}, kind={self.kind!r}, name={self.name!r}, active={self.active!r})"


# ---------------------------------------------------------------------------
# Search audit and LLM usage (docs/search-contract.md, stage 2)
# ---------------------------------------------------------------------------


class SearchInterpretationLog(Base):
    """Audit record of one attempt to interpret a natural-language search query.

    Stores the raw user query, the raw LLM response, the parsed/normalised
    interpretation and the outcome status (see InterpretationStatus in
    library/search/types.py). User feedback and a corrected interpretation are
    attached to the same row. Rows expire after the retention window
    (ADR-017: 90 days) via expires_at; raw queries may contain private data.
    """

    __tablename__ = "search_interpretation_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    raw_query: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))
    parser_version: Mapped[str | None] = mapped_column(String(50))
    prompt_version: Mapped[str | None] = mapped_column(String(50))
    raw_response: Mapped[str | None] = mapped_column(Text)
    parsed_query: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(50))
    error_message: Mapped[str | None] = mapped_column(Text)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    llm_latency_ms: Mapped[int | None] = mapped_column(Integer)
    search_latency_ms: Mapped[int | None] = mapped_column(Integer)
    result_count: Mapped[int | None] = mapped_column(Integer)
    feedback_verdict: Mapped[str | None] = mapped_column(String(20))
    feedback_comment: Mapped[str | None] = mapped_column(Text)
    corrected_query: Mapped[dict | None] = mapped_column(JSONB)
    feedback_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    expires_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=sa_text("NOW() + INTERVAL '90 days'"),
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('parsed', 'ambiguous', 'invalid_json', 'validation_error', 'llm_error', 'fallback')",
            name="ck_search_interpretation_logs_status",
        ),
        CheckConstraint(
            "feedback_verdict IS NULL OR feedback_verdict IN ('correct', 'partially_correct', 'incorrect')",
            name="ck_search_interpretation_logs_feedback",
        ),
        Index("idx_search_interpretation_logs_created", "created_at"),
        Index("idx_search_interpretation_logs_status_created", "status", "created_at"),
        Index("idx_search_interpretation_logs_expires", "expires_at"),
    )

    usage_logs: Mapped[list["LlmUsageLog"]] = relationship(back_populates="search_interpretation_log")

    def __repr__(self) -> str:
        return (
            f"SearchInterpretationLog(id={self.id!r}, status={self.status!r}, "
            f"fallback_used={self.fallback_used!r}, created_at={self.created_at!r})"
        )


class SearchTrace(Base):
    """What one search execution did (library/search/trace.py). Rows expire after 30 days."""

    __tablename__ = "search_traces"

    id: Mapped[int] = mapped_column(primary_key=True)
    interpretation_log_id: Mapped[int | None] = mapped_column(
        ForeignKey("search_interpretation_logs.id", ondelete="SET NULL"),
    )
    trace: Mapped[dict] = mapped_column(JSONB, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    expires_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=sa_text("NOW() + INTERVAL '30 days'"),
    )

    __table_args__ = (Index("idx_search_traces_expires", "expires_at"),)


class DocumentBrowseEvent(Base):
    """UI-driven executions; independent audit transaction and 90-day retention."""

    __tablename__ = "document_browse_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    browse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=sa_text("1"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=sa_text("NOW() + INTERVAL '90 days'"),
    )
    source_view: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    query_text: Mapped[str | None] = mapped_column(Text)
    effective_query: Mapped[str | None] = mapped_column(Text)
    requested_mode: Mapped[str] = mapped_column(Text)
    execution_mode: Mapped[str] = mapped_column(Text)
    filters: Mapped[dict] = mapped_column(JSONB)
    changed_fields: Mapped[list] = mapped_column(JSONB)
    criteria_origin: Mapped[dict] = mapped_column(JSONB)
    sort: Mapped[str] = mapped_column(Text)
    page_size: Mapped[int] = mapped_column(Integer)
    offset: Mapped[int] = mapped_column(Integer)
    returned_count: Mapped[int | None] = mapped_column(Integer)
    total_count: Mapped[int | None] = mapped_column(Integer)
    has_more: Mapped[bool | None] = mapped_column(Boolean)
    outcome: Mapped[str] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    interpretation_log_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("search_interpretation_logs.id", ondelete="SET NULL"),
    )

    __table_args__ = (
        CheckConstraint("source_view IN ('document_list', 'search')", name="ck_document_browse_events_source_view"),
        CheckConstraint(
            "action IN ('initial_load','submit','filter_change','sort_change','page_change',"
            "'page_size_change','clear','refresh','correction')", name="ck_document_browse_events_action",
        ),
        CheckConstraint(
            "outcome IN ('success','error','clarification_required')", name="ck_document_browse_events_outcome",
        ),
        Index("idx_document_browse_events_created", "created_at"),
        Index("idx_document_browse_events_expires", "expires_at"),
        Index("idx_document_browse_events_source_created", "source_view", "created_at"),
    )


class LlmPricing(Base):
    """Versioned price list entry for one provider/model.

    Rows are immutable facts: a price change is a new row with a new
    pricing_version and effective_from, never an UPDATE — historical usage
    records must keep pointing at the rates that were valid when they were
    written. At most one open-ended (effective_to IS NULL) row per
    provider/model is allowed (partial unique index).
    """

    __tablename__ = "llm_pricing"

    id: Mapped[int] = mapped_column(primary_key=True)
    pricing_version: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    pricing_mode: Mapped[str] = mapped_column(String(20), nullable=False)
    input_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    output_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    effective_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[datetime.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "pricing_mode IN ('per_token', 'per_request', 'credits', 'subscription', 'free', 'unknown')",
            name="ck_llm_pricing_mode",
        ),
        Index(
            "uq_llm_pricing_active_model",
            "provider",
            "model",
            unique=True,
            postgresql_where=sa_text("effective_to IS NULL"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"LlmPricing(id={self.id!r}, pricing_version={self.pricing_version!r}, "
            f"provider={self.provider!r}, model={self.model!r})"
        )


class LlmCallPayload(Base):
    """Expiring request/response audit; usage accounting survives payload deletion."""

    __tablename__ = "llm_call_payloads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usage_log_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("llm_usage_logs.id", ondelete="SET NULL"),
    )
    document_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("documents.id", ondelete="SET NULL"),
    )
    operation: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(100))
    system_prompt: Mapped[str | None] = mapped_column(Text)
    request_text: Mapped[str | None] = mapped_column(Text)
    response_text: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    request_extra: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    request_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    response_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("ix_llm_call_payloads_usage_log_id", "usage_log_id"),
        Index("ix_llm_call_payloads_document_created", "document_id", "created_at"),
        Index("ix_llm_call_payloads_created_at", "created_at"),
    )


class LlmUsageLog(Base):
    """One record per LLM/embedding call, independent of provider and model.

    Token counts are measured facts and are stored even when no price is
    known. Rates and currency are a denormalised snapshot of the pricing row
    used at write time, so later price changes never alter history. Money is
    NUMERIC/Decimal only; cost_status says how cost_amount was obtained
    (reported/estimated/allocated) or 'unknown' when it could not be.
    """

    __tablename__ = "llm_usage_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[str | None] = mapped_column(String(64))
    search_interpretation_log_id: Mapped[int | None] = mapped_column(
        ForeignKey("search_interpretation_logs.id", ondelete="SET NULL"),
    )
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
    )
    analysis_job_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("document_analysis_jobs.id", ondelete="SET NULL"),
    )
    queue_job_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("jobs.id", name="fk_llm_usage_logs_queue_job", ondelete="SET NULL"),
    )
    analysis_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_analysis_runs.id", ondelete="SET NULL"),
    )
    operation: Mapped[str] = mapped_column(String(50), nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    prompt_dependencies: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    endpoint: Mapped[str | None] = mapped_column(String(200))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    total_tokens: Mapped[int | None] = mapped_column(Integer)
    credits_used: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 6))
    pricing_mode: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'unknown'"))
    pricing_version: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("llm_pricing.pricing_version"),
    )
    input_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    output_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    cost_amount: Mapped[decimal.Decimal | None] = mapped_column(Numeric(18, 10))
    cost_currency: Mapped[str | None] = mapped_column(String(3))
    cost_status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'unknown'"))
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("TRUE"))
    error_code: Mapped[str | None] = mapped_column(String(100))
    called_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            "pricing_mode IN ('per_token', 'per_request', 'credits', 'subscription', 'free', 'unknown')",
            name="ck_llm_usage_logs_pricing_mode",
        ),
        CheckConstraint(
            "cost_status IN ('reported', 'estimated', 'allocated', 'unknown')",
            name="ck_llm_usage_logs_cost_status",
        ),
        CheckConstraint(
            "(prompt_tokens IS NULL OR prompt_tokens >= 0)"
            " AND (completion_tokens IS NULL OR completion_tokens >= 0)"
            " AND (total_tokens IS NULL OR total_tokens >= 0)",
            name="ck_llm_usage_logs_tokens_nonneg",
        ),
        Index("idx_llm_usage_logs_called", "called_at"),
        Index("idx_llm_usage_logs_operation_called", "operation", "called_at"),
        Index("idx_llm_usage_logs_provider_model_called", "provider", "model", "called_at"),
        Index("idx_llm_usage_logs_document_called", "document_id", "called_at"),
        Index("idx_llm_usage_logs_analysis_job", "analysis_job_id"),
        Index("idx_llm_usage_logs_queue_job", "queue_job_id"),
        Index("idx_llm_usage_logs_analysis_run", "analysis_run_id"),
        Index(
            "idx_llm_usage_logs_interpretation",
            "search_interpretation_log_id",
            postgresql_where=sa_text("search_interpretation_log_id IS NOT NULL"),
        ),
    )

    search_interpretation_log: Mapped["SearchInterpretationLog | None"] = relationship(
        back_populates="usage_logs",
    )
    pricing: Mapped["LlmPricing | None"] = relationship(foreign_keys=[pricing_version])

    def __repr__(self) -> str:
        return (
            f"LlmUsageLog(id={self.id!r}, operation={self.operation!r}, provider={self.provider!r}, "
            f"model={self.model!r}, cost_status={self.cost_status!r})"
        )


class ExternalServiceEvent(Base):
    """Outcome of one real request to a non-LLM external dependency."""

    __tablename__ = "external_service_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    service: Mapped[str] = mapped_column(String(50), nullable=False)
    operation: Mapped[str] = mapped_column(String(100), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(100))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(),
    )

    __table_args__ = (
        Index("idx_external_service_events_service_occurred", "service", "occurred_at"),
    )


class ToolCandidate(Base):
    """Bielik-detected tool/technology mention pending human review (Epic 43)."""

    __tablename__ = "tool_candidates"

    prompt_version: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'pending'"))
    source_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    context_snippet: Mapped[str | None] = mapped_column(Text)
    detected_by: Mapped[str] = mapped_column(String(50), nullable=False, server_default=sa_text("'bielik'"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'accepted', 'rejected', 'deferred')", name="ck_tool_candidates_status"),
        Index("idx_tool_candidates_source_status", "source_document_id", "status"),
    )


class ToolRecommendation(Base):
    """A recommendation worth remembering before it becomes a personally approved Tool.

    This deliberately preserves the distinction between somebody else's
    recommendation and a tool that has been evaluated and written to the
    personal catalog/Obsidian.
    """

    __tablename__ = "tool_recommendations"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    homepage_url: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'watchlist'"))
    personal_note: Mapped[str | None] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    source_context: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_candidate_id: Mapped[int | None] = mapped_column(ForeignKey("tool_candidates.id", ondelete="SET NULL"))
    # Vault-relative path of the Obsidian note that already describes this tool (may predate the radar entry).
    obsidian_note_path: Mapped[str | None] = mapped_column(Text)
    # The catalog tool (Spis narzędzi) this radar entry became or is described by; set when the entry is adopted.
    tool_id: Mapped[int | None] = mapped_column(ForeignKey("tools.id", ondelete="SET NULL"))
    # Lowercase free-form tags (docker, kubernetes, sbom); ``category`` stays the one catalog section.
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    # Further pages about the tool next to ``homepage_url``: [{"url": "https://…", "label": "Docs"}]. Repository
    # links (GitHub/GitLab) here are counted in the radar's repository statistics together with the homepage.
    links: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('watchlist', 'compare', 'testing', 'test_future', 'adopted', 'phasing_out', 'rejected', 'archived')",
            name="ck_tool_recommendations_status",
        ),
        Index("idx_tool_recommendations_status_created", "status", "created_at"),
        Index("idx_tool_recommendations_source_candidate", "source_candidate_id"),
        Index("idx_tool_recommendations_tool", "tool_id"),
        # One radar entry per tool name; a new mention of a known tool adds evidence instead of a row.
        Index("uq_tool_recommendations_name_lower", sa_text("lower(name)"), unique=True),
    )

    source_document: Mapped["Document | None"] = relationship(foreign_keys=[source_document_id])
    source_candidate: Mapped["ToolCandidate | None"] = relationship(foreign_keys=[source_candidate_id])
    evidences: Mapped[list["ToolRecommendationEvidence"]] = relationship(
        back_populates="tool_recommendation", cascade="all, delete-orphan",
    )


class LlmModel(Base):
    """A language model the household may pick for a task (ADR-032).

    The database is the allowlist: ``library/llm_model_store.py`` reads these rows (short TTL cache)
    and falls back to the seed in code only while the database is unreachable. ``status`` is
    ``active`` / ``deprecated`` (still offered, with a warning and ``retires_on``) / ``retired``
    (hidden from every picker). Prices stay in ``llm_pricing``; limits of OpenRouter models come
    from the live OpenRouter catalog.
    """

    __tablename__ = "llm_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    external: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    special_tasks: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default=sa_text("'active'"))
    retires_on: Mapped[datetime.date | None] = mapped_column(Date)
    # History shown on /llm-models: when Lenie got the model and when it stopped offering it.
    added_on: Mapped[datetime.date | None] = mapped_column(Date, server_default=sa_text("CURRENT_DATE"))
    retired_on: Mapped[datetime.date | None] = mapped_column(Date)
    # ``suspended`` is temporary: hidden like ``retired`` but not history; the reason is required.
    suspended_reason: Mapped[str | None] = mapped_column(Text)
    suspended_at: Mapped[datetime.date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    # Provider limits in tokens, NULL = unknown. OpenRouter models take theirs from the live catalog instead.
    context_length: Mapped[int | None] = mapped_column(Integer)
    max_output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('active', 'deprecated', 'retired', 'suspended')", name="ck_llm_models_status"),
        CheckConstraint("context_length IS NULL OR context_length > 0", name="ck_llm_models_context_length"),
        CheckConstraint("max_output_tokens IS NULL OR max_output_tokens > 0", name="ck_llm_models_max_output_tokens"),
    )

    def __repr__(self) -> str:
        return f"LlmModel(id={self.id!r}, model_id={self.model_id!r}, status={self.status!r})"


class AppSetting(Base):
    """One UI-chosen setting (for example ``tool_tags_model``); the value is any JSON."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[object] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ToolRecommendationEvidence(Base):
    """One directed provenance path supporting a tool recommendation.

    ``catalog_url`` is the intermediate external node (for example an Awesome
    list); ``recommender_document`` is the optional upstream Lenie document
    which recommended that catalog. More than one row may point at the same
    tool, so independent recommendations are never lost during deduplication.
    """

    __tablename__ = "tool_recommendation_evidence"

    prompt_version: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[int] = mapped_column(primary_key=True)
    tool_recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("tool_recommendations.id", ondelete="CASCADE"), nullable=False,
    )
    relation_type: Mapped[str] = mapped_column(String(30), nullable=False, server_default=sa_text("'listed_in'"))
    catalog_url: Mapped[str | None] = mapped_column(Text)
    catalog_label: Mapped[str | None] = mapped_column(String(255))
    context: Mapped[str | None] = mapped_column(Text)
    recommender_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint("relation_type IN ('listed_in', 'recommended_by', 'mentioned_in')", name="ck_tool_recommendation_evidence_relation_type"),
        Index("idx_tool_recommendation_evidence_tool", "tool_recommendation_id"),
        Index("idx_tool_recommendation_evidence_recommender", "recommender_document_id"),
    )

    tool_recommendation: Mapped["ToolRecommendation"] = relationship(back_populates="evidences")
    recommender_document: Mapped["Document | None"] = relationship(foreign_keys=[recommender_document_id])


class ToolRelation(Base):
    """A directed relation between two radar entries (e.g. Floci ``works_with`` AWS).

    Proposed automatically from the text of the document that introduced a tool
    (``detected_by='name_match'``) and confirmed or rejected by a human, like
    ``document_links`` (ADR-026). A rejected edge is never revived by detection.
    """

    __tablename__ = "tool_relations"

    id: Mapped[int] = mapped_column(primary_key=True)
    from_tool_id: Mapped[int] = mapped_column(ForeignKey("tool_recommendations.id", ondelete="CASCADE"), nullable=False)
    to_tool_id: Mapped[int] = mapped_column(ForeignKey("tool_recommendations.id", ondelete="CASCADE"), nullable=False)
    relation: Mapped[str] = mapped_column(String(30), nullable=False, server_default=sa_text("'works_with'"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'proposed'"))
    detected_by: Mapped[str] = mapped_column(String(30), nullable=False, server_default=sa_text("'name_match'"))
    context: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("relation IN ('works_with', 'emulates', 'alternative_to')", name="ck_tool_relations_relation"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_tool_relations_status"),
        CheckConstraint("from_tool_id <> to_tool_id", name="ck_tool_relations_not_self"),
        UniqueConstraint("from_tool_id", "to_tool_id", "relation", name="uq_tool_relations_edge"),
        Index("idx_tool_relations_to", "to_tool_id"),
    )


class GithubRepoStats(Base):
    """Latest public GitHub or GitLab numbers for one repository (stars, forks, activity).

    Keyed by the lower-cased ``owner/repo`` so every surface that shows a
    repository — the tool radar, the tool catalog, a saved link — shares one
    row and one API call. This is a snapshot, not a history: a refresh
    overwrites the numbers. ``status`` is ``not_found`` when GitHub answered
    404 (the last known numbers are kept).
    """

    __tablename__ = "github_repo_stats"

    id: Mapped[int] = mapped_column(primary_key=True)
    full_name_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    # github: key is ``owner/repo``; gitlab: key is ``host/group/.../project`` (the dot in the host keeps keys apart).
    provider: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'github'"))
    host: Mapped[str] = mapped_column(String(255), nullable=False, server_default=sa_text("'github.com'"))
    owner: Mapped[str] = mapped_column(String(255), nullable=False)
    repo: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    stars: Mapped[int | None] = mapped_column()
    forks: Mapped[int | None] = mapped_column()
    watchers: Mapped[int | None] = mapped_column()
    open_issues: Mapped[int | None] = mapped_column()
    language: Mapped[str | None] = mapped_column(String(100))
    license: Mapped[str | None] = mapped_column(String(100))
    # The repository's "Website" field (GitHub only): a hint for the entry's own homepage, never applied by itself.
    homepage: Mapped[str | None] = mapped_column(Text)
    # The repository's own topics (the "About" chips), as GitHub spells them.
    topics: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    repo_created_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    pushed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'ok'"))
    fetched_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint("status IN ('ok', 'not_found')", name="ck_github_repo_stats_status"),
        CheckConstraint("provider IN ('github', 'gitlab')", name="ck_github_repo_stats_provider"),
    )


class Tool(Base):
    """Human-approved tool/technology entity, written to Obsidian (Epic 46/47).

    Schema pulled forward from Story 46.1 by Story 44.2 — AC #5's trigram
    duplicate check needs a real `name` column to query against. See Story
    44.2 Dev Notes for why this deviates from Story 43.1's "don't create
    tables ahead of their assigned story" precedent. Only the schema is
    pulled forward — POST /tools, obsidian_vault.py, and the write sequence
    remain Epic 46/47 (backlog).
    """

    __tablename__ = "tools"

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, server_default=sa_text("gen_random_uuid()::text")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category_tags: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    homepage_url: Mapped[str | None] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(String(100))
    pricing: Mapped[str | None] = mapped_column(Text)
    github_url: Mapped[str | None] = mapped_column(Text)
    wikipedia_url: Mapped[str | None] = mapped_column(Text)
    pricing_url: Mapped[str | None] = mapped_column(Text)
    pricing_type: Mapped[str | None] = mapped_column(String(30))
    app_type: Mapped[str | None] = mapped_column(String(100))
    # What the tool is for (the note template's "Purpose") and where it runs ("Works on", e.g. "Linux, macOS (brew)").
    purpose: Mapped[str | None] = mapped_column(Text)
    works_on: Mapped[str | None] = mapped_column(Text)
    # Further pages about the tool that have no field of their own: [{"url": "https://…", "label": "Docker Hub"}].
    links: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    key_points: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    important_commands: Mapped[str | None] = mapped_column(Text)
    # The tool is still in use but being phased out (e.g. Obsidian); migration_note says where to / why.
    migrating_away: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    migration_note: Mapped[str | None] = mapped_column(Text)
    # The catalog tool being moved to (optional; set only while migrating_away).
    migration_target_tool_id: Mapped[int | None] = mapped_column(ForeignKey("tools.id", ondelete="SET NULL"))
    personal_notes: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    source_candidate_id: Mapped[int | None] = mapped_column(ForeignKey("tool_candidates.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'accepted'"))
    obsidian_note_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ToolSource(Base):
    """Where the user learned about a catalog tool (a course, a newsletter...): tool <-> knowledge source, M:N."""

    __tablename__ = "tool_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    tool_id: Mapped[int] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), nullable=False)
    source_id: Mapped[int] = mapped_column(ForeignKey("discovery_sources.id", ondelete="CASCADE"), nullable=False)
    # A lesson link, a quote, "odcinek 5" - whatever tells where inside the source the tool appeared.
    context: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    source: Mapped["DiscoverySource"] = relationship("DiscoverySource")

    __table_args__ = (
        UniqueConstraint("tool_id", "source_id", name="uq_tool_sources_tool_source"),
        Index("idx_tool_sources_source", "source_id"),
    )


class SourceChannel(Base):
    """A platform-specific channel belonging to a knowledge source."""

    __tablename__ = "source_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("discovery_sources.id", ondelete="CASCADE"), nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(Text)
    is_paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    subscribed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("platform IN ('youtube', 'spotify', 'patronite', 'website', 'other')",
                        name="ck_source_channels_platform"),
        CheckConstraint("url IS NULL OR url ~* '^https?://'", name="ck_source_channels_url"),
        UniqueConstraint("platform", "external_id", name="uq_source_channels_platform_external_id"),
        UniqueConstraint("platform", "name", name="uq_source_channels_platform_name"),
    )


class SourcePerson(Base):
    """Who stands behind a knowledge source (the host of a channel, the author of a course): source <-> person, M:N."""

    __tablename__ = "source_persons"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("discovery_sources.id", ondelete="CASCADE"), nullable=False)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), nullable=False)
    # author | host | instructor | guest | other
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'author'"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    person: Mapped["Person"] = relationship("Person")

    __table_args__ = (
        UniqueConstraint("source_id", "person_id", name="uq_source_persons_source_person"),
        Index("idx_source_persons_person", "person_id"),
    )


class ObsidianNoteVersion(Base):
    """Content-before/after snapshot for every vault write (Epic 47).

    Re-homed unchanged from archived Epic 38 Story 38.1 -- see Story 47.1
    Dev Notes. `tool_id` replaces the archived design's `article_id`
    since every write on this PRD's path is a Tool save, never a note
    about an article.
    """

    __tablename__ = "obsidian_note_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    note_path: Mapped[str] = mapped_column(Text, nullable=False)
    content_before: Mapped[str | None] = mapped_column(Text)
    content_after: Mapped[str] = mapped_column(Text, nullable=False)
    user_prompt: Mapped[str | None] = mapped_column(Text)
    tool_id: Mapped[int | None] = mapped_column(ForeignKey("tools.id", ondelete="SET NULL"))
    changed_by: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("'backend'"))
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ContactCategory(Base):
    """Lookup table for contact categories (e.g. "Osoba prywatna").

    Managed from the UI (like DiscoverySource) rather than a fixed enum, so
    new categories don't require a migration.
    """

    __tablename__ = "contact_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return f"ContactCategory(id={self.id!r}, name={self.name!r})"


class ContactPhoto(Base):
    """One immutable image file, with independently maintained descriptions.

    Several contacts can reference the same photo. Replacing a contact's photo
    must create a new storage key so it cannot change another person's photo.
    """

    __tablename__ = "contact_photos"

    __table_args__ = (
        CheckConstraint("subject_kind IN ('people', 'no_people', 'unknown')", name="ck_contact_photos_subject_kind"),
        CheckConstraint("people_count >= 0", name="ck_contact_photos_people_count"),
    )
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), unique=True, nullable=False,
                                  server_default=sa_text("gen_random_uuid()"))
    subject_kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=sa_text("'unknown'"))
    people_count: Mapped[int | None] = mapped_column(Integer)
    classification_prompt_version: Mapped[str | None] = mapped_column(String(64))
    classification_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))

    storage_key: Mapped[str] = mapped_column(Text, primary_key=True)
    user_description: Mapped[str | None] = mapped_column(Text)
    user_description_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    ai_descriptions: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ContactPhotoLink(Base):
    """A contact's association with a photo, retained after avatar replacement."""

    __tablename__ = "contact_photo_links"

    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    storage_key: Mapped[str] = mapped_column(ForeignKey("contact_photos.storage_key"), primary_key=True)
    depicts_contact: Mapped[bool | None] = mapped_column(Boolean)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class Contact(Base):
    """Private contact book entry — independent of the NER persons registry
    (library/person_registry.py): a contact here may never appear in any
    document. google_contact_resource_name is a placeholder for a future
    Google Contacts sync (no sync logic exists yet).
    """

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(
        String(100), nullable=False, unique=True, server_default=func.gen_random_uuid(),
    )
    category_id: Mapped[int] = mapped_column(ForeignKey("contact_categories.id"), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str | None] = mapped_column(String(100))
    gender: Mapped[str | None] = mapped_column(String(20))
    display_label: Mapped[str | None] = mapped_column(String(200))
    phone_number: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(255))
    phone_numbers: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    email_addresses: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    company: Mapped[str | None] = mapped_column(String(200))
    position: Mapped[str | None] = mapped_column(String(200))
    current_city: Mapped[str | None] = mapped_column(String(200))
    hometown: Mapped[str | None] = mapped_column(String(200))
    birthday: Mapped[datetime.date | None] = mapped_column(Date)
    birthday_month: Mapped[int | None] = mapped_column(SmallInteger)
    birthday_day: Mapped[int | None] = mapped_column(SmallInteger)
    birthday_year: Mapped[int | None] = mapped_column(SmallInteger)
    pesel: Mapped[str | None] = mapped_column(String(11), unique=True)
    notes: Mapped[str | None] = mapped_column(Text)
    private_notes: Mapped[str | None] = mapped_column(Text)
    google_contact_resource_name: Mapped[str | None] = mapped_column(String(255), unique=True)
    whatsapp_profile: Mapped[dict | None] = mapped_column(JSONB)
    languages: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    nationality: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sa_text("'[]'::jsonb"))
    photo_storage_key: Mapped[str | None] = mapped_column(ForeignKey("contact_photos.storage_key"))
    photo_thumbnail_storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    category: Mapped["ContactCategory"] = relationship(foreign_keys=[category_id])
    groups: Mapped[list["ContactGroup"]] = relationship(
        secondary="contact_group_memberships", back_populates="contacts",
    )
    interests: Mapped[list["ContactInterest"]] = relationship(
        secondary="contact_interest_memberships", back_populates="contacts",
    )
    alternate_names: Mapped[list["ContactAlternateName"]] = relationship(
        foreign_keys="ContactAlternateName.contact_id", back_populates="contact", cascade="all, delete-orphan",
    )
    events: Mapped[list["ContactGroupEvent"]] = relationship(
        secondary="contact_event_participants", back_populates="participants", passive_deletes=True,
    )

    __table_args__ = (
        Index("idx_contacts_last_name", "last_name"),
        Index("idx_contacts_category", "category_id"),
        Index("idx_contacts_is_archived", "is_archived"),
    )

    def __repr__(self) -> str:
        return f"Contact(id={self.id!r}, last_name={self.last_name!r})"


event.listen(Contact, "before_insert", sync_contact_channels)
event.listen(Contact, "before_update", sync_contact_channels)


class ContactLink(Base):
    """Generic social/profile links, including LinkedIn, for a contact.

    LinkedIn confirmation and imports reuse an existing LinkedIn link row.
    """

    __tablename__ = "contact_links"
    __table_args__ = (
        CheckConstraint(
            "link_type IN ('linkedin', 'facebook', 'instagram', 'twitter', 'website', 'fixly', 'luma', 'other')",
            name="ck_contact_links_link_type",
        ),
        Index("idx_contact_links_contact", "contact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    link_type: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])

    def __repr__(self) -> str:
        return f"ContactLink(id={self.id!r}, contact_id={self.contact_id!r}, link_type={self.link_type!r})"


class ContactFamilyCreation(Base):
    """Idempotency and provenance for an explicitly requested family batch."""

    __tablename__ = "contact_family_creations"

    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    request_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ContactRelationship(Base):
    """Directional link between two contacts (e.g. spouse, child).

    relationship_type describes what related_contact_id is to contact_id —
    (contact_id=Adam, related_contact_id=Zofia, relationship_type="żona")
    reads "Zofia is Adam's wife". Single row, no automatic reciprocal
    row/label — the UI shows outgoing and incoming rows separately instead
    of guessing Polish kinship-term inflection.

    start_date/end_date are optional and apply to any relationship_type, not
    just employment — e.g. "kolega z przedszkola"/"kolega z liceum" with the
    years attended, or a "pracownik" row with the employment period. Also how
    a contact of category "firma" (Contact.company used as a lightweight
    company record — no separate companies table) is linked to the people
    who work/worked there, so "who works/worked at company X" is a query on
    this table instead of free-text ContactOrganization.organization_name.
    """

    __tablename__ = "contact_relationships"
    __table_args__ = (
        CheckConstraint("contact_id != related_contact_id", name="ck_contact_relationships_not_self"),
        UniqueConstraint("contact_id", "related_contact_id", "relationship_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    related_contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(50), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])
    related_contact: Mapped["Contact"] = relationship(foreign_keys=[related_contact_id])

    def __repr__(self) -> str:
        return (
            f"ContactRelationship(id={self.id!r}, contact_id={self.contact_id!r}, "
            f"related_contact_id={self.related_contact_id!r}, relationship_type={self.relationship_type!r})"
        )


class ContactLookupResult(Base):
    """One OSINT lookup attempt for a contact (e.g. from /lenie-person-lookup):
    either "searched and found nothing" (status=no_results) or "found a
    possible match, not confirmed" (status=candidate) — a contact can have
    several candidate rows of the same lookup_type. Confirming a candidate
    is a status update here; a confirmed LinkedIn URL is also saved in
    contact_links, updating an existing LinkedIn link when present.
    """

    __tablename__ = "contact_lookup_results"
    __table_args__ = (
        CheckConstraint(
            "lookup_type IN ('phone', 'linkedin', 'web', 'email', 'facebook')",
            name="ck_contact_lookup_results_lookup_type",
        ),
        CheckConstraint(
            "status IN ('no_results', 'candidate', 'confirmed', 'rejected')",
            name="ck_contact_lookup_results_status",
        ),
        Index("idx_contact_lookup_results_contact", "contact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    lookup_type: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    query_used: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    searched_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])

    def __repr__(self) -> str:
        return (
            f"ContactLookupResult(id={self.id!r}, contact_id={self.contact_id!r}, "
            f"lookup_type={self.lookup_type!r}, status={self.status!r})"
        )


class Address(Base):
    """Shared physical address, e.g. a household used by both spouses.
    Editing one row reaches every linked contact; future proximity searches
    can match that same location without relying on duplicated free text.
    Geocoding is a separate phase; location is its spatial source of truth.
    """

    __tablename__ = "addresses"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(Text)
    street: Mapped[str | None] = mapped_column(String(200))
    building_number: Mapped[str | None] = mapped_column(String(20))
    block_number: Mapped[str | None] = mapped_column(String(20))
    apartment_number: Mapped[str | None] = mapped_column(String(20))
    postal_code: Mapped[str | None] = mapped_column(String(10))
    city: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str | None] = mapped_column(String(100))
    latitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[float | None] = mapped_column(Numeric(9, 6))
    location: Mapped[object | None] = mapped_column(GeographyPoint())
    geocode_id: Mapped[int | None] = mapped_column(ForeignKey("geocode_cache.id", ondelete="SET NULL"))
    verified_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ContactAddress(Base):
    """A contact's use of a shared address, with its own role and priority.
    Spouses can share one household row while a contact also has a summer
    house. An address edit or proximity match then reaches all its contacts.
    role is an open vocabulary, like ContactRelationship.relationship_type.
    """

    __tablename__ = "contact_addresses"
    __table_args__ = (
        Index("idx_contact_addresses_contact", "contact_id"),
        # Active stays only: the same shared address can be a person's home twice (moved away and back).
        Index("uq_contact_addresses_active_contact_address", "contact_id", "address_id", unique=True,
              postgresql_where=sa_text("NOT is_archived")),
        CheckConstraint("valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
                        name="ck_contact_addresses_valid_period"),
        CheckConstraint("NOT (is_archived AND is_primary)", name="ck_contact_addresses_archived_not_primary"),
        CheckConstraint(
            "(valid_from_precision IS NULL OR (valid_from IS NOT NULL AND valid_from_precision IN ('day', 'month', 'year')))"
            " AND (valid_to_precision IS NULL OR (valid_to IS NOT NULL AND valid_to_precision IN ('day', 'month', 'year')))",
            name="ck_contact_addresses_date_precision"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    address_id: Mapped[int] = mapped_column(ForeignKey("addresses.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str | None] = mapped_column(String(50))
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    # Period the contact was reachable at this address (either end may be unknown), and an
    # explicit "former address" flag: a dated stay can be archived, and so can one with no dates.
    valid_from: Mapped[datetime.date | None] = mapped_column(Date)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    # How much of valid_from/valid_to is meaningful: 'year' / 'month' / 'day' (NULL = a full day).
    # valid_from holds the first day of that period, valid_to the last (see library/partial_dates.py).
    valid_from_precision: Mapped[str | None] = mapped_column(Text)
    valid_to_precision: Mapped[str | None] = mapped_column(Text)
    is_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    address: Mapped["Address"] = relationship(foreign_keys=[address_id])
    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])


class ContactOrganization(Base):
    """One organizational affiliation of a contact. A contact can have
    several at once — the common Polish pattern this exists for is one JDG
    (jednoosobowa dzialalnosc gospodarcza, often opened purely for tax
    optimization) alongside a separate full-time job, plus maybe an unpaid
    board seat. contacts.company/position stay a single-value "headline"
    field; this table is the structured, multi-row picture.

    org_type: 'employment' (etat), 'jdg' (sole proprietorship), 'board'
    (unpaid officer/board role), 'ownership' (equity in a company, not a
    JDG), 'other'. status mirrors ContactLookupResult so an OSINT hit can be
    recorded here directly as 'candidate' and promoted later. address is
    this organization's own registered/business address — separate from
    contacts.address (the contact's personal address); the two coinciding
    for a JDG is a hypothesis to verify, never assumed.
    """

    __tablename__ = "contact_organizations"
    __table_args__ = (
        CheckConstraint(
            "org_type IN ('employment', 'jdg', 'board', 'ownership', 'other')",
            name="ck_contact_organizations_org_type",
        ),
        CheckConstraint(
            "status IN ('candidate', 'confirmed', 'rejected')", name="ck_contact_organizations_status",
        ),
        CheckConstraint(
            "registry IS NULL OR registry IN ('ceidg', 'krs', 'other')",
            name="ck_contact_organizations_registry",
        ),
        Index("idx_contact_organizations_contact", "contact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    org_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # Which official register the entity is in: 'ceidg' (sole proprietorship),
    # 'krs' (company/foundation/association), 'other', NULL = not known yet.
    # Independent of org_type, which is the person's relation to the entity.
    registry: Mapped[str | None] = mapped_column(String(10))
    organization_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str | None] = mapped_column(String(200))
    nip: Mapped[str | None] = mapped_column(String(15))
    regon: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(Text)
    correspondence_address: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(Text)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    suspended_at: Mapped[datetime.date | None] = mapped_column(Date)
    verified_at: Mapped[datetime.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    source_url: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])

    def __repr__(self) -> str:
        return (
            f"ContactOrganization(id={self.id!r}, contact_id={self.contact_id!r}, "
            f"org_type={self.org_type!r}, organization_name={self.organization_name!r})"
        )


class ContactGroup(Base):
    """User-managed many-to-many group for the private contact book (e.g.
    "Tuwima Gardens", "Rodzina") — distinct from ContactCategory, which is a
    single-value type classification per contact.
    """

    __tablename__ = "contact_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contacts: Mapped[list["Contact"]] = relationship(
        secondary="contact_group_memberships", back_populates="groups",
    )

    def __repr__(self) -> str:
        return f"ContactGroup(id={self.id!r}, name={self.name!r})"


class ContactGroupMembership(Base):
    __tablename__ = "contact_group_memberships"

    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("contact_groups.id", ondelete="RESTRICT"), primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_contact_group_memberships_group_id", "group_id"),
    )


class ContactInterest(Base):
    """Shared interest dictionary for the private contact book."""

    __tablename__ = "contact_interests"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contacts: Mapped[list["Contact"]] = relationship(
        secondary="contact_interest_memberships", back_populates="interests",
    )

    def __repr__(self) -> str:
        return f"ContactInterest(id={self.id!r}, name={self.name!r})"


class ContactInterestMembership(Base):
    __tablename__ = "contact_interest_memberships"

    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    interest_id: Mapped[int] = mapped_column(ForeignKey("contact_interests.id", ondelete="RESTRICT"), primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_contact_interest_memberships_interest_id", "interest_id"),
    )


class ContactEventParticipant(Base):
    __tablename__ = "contact_event_participants"

    event_id: Mapped[int] = mapped_column(ForeignKey("contact_group_events.id", ondelete="CASCADE"), primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_contact_event_participants_contact_id", "contact_id"),
    )


class ContactGroupEvent(Base):
    """A personal life event scoped to a group, specific contact participants, or both.

    A journal note can describe multiple events, and an event need not have
    a note yet.
    """

    __tablename__ = "contact_group_events"
    __table_args__ = (
        Index("idx_contact_group_events_group_id", "group_id"),
        Index("idx_contact_group_events_event_date", "event_date"),
        CheckConstraint("event_date_end IS NULL OR event_date_end >= event_date",
                        name="ck_contact_group_events_date_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("contact_groups.id", ondelete="CASCADE"), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    event_date: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    event_date_end: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text)
    source_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    group: Mapped["ContactGroup | None"] = relationship(foreign_keys=[group_id])
    participants: Mapped[list["Contact"]] = relationship(
        secondary="contact_event_participants", back_populates="events", passive_deletes=True,
        order_by="Contact.id",
    )
    source_document: Mapped["Document | None"] = relationship(foreign_keys=[source_document_id])
    links: Mapped[list["ContactGroupEventLink"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", passive_deletes=True, order_by="ContactGroupEventLink.id",
    )

    def __repr__(self) -> str:
        return f"ContactGroupEvent(id={self.id!r}, group_id={self.group_id!r}, title={self.title!r})"


class ContactGroupEventLink(Base):
    """A web page about an event: its Luma/Meetup page, slides, a recording.

    Several per event; ``luma`` is the key a Luma guest list is matched against.
    """

    __tablename__ = "contact_group_event_links"
    __table_args__ = (
        CheckConstraint("link_type IN ('luma', 'meetup', 'slides', 'recording', 'other')",
                        name="ck_contact_group_event_links_link_type"),
        Index("idx_contact_group_event_links_event", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("contact_group_events.id", ondelete="CASCADE"), nullable=False)
    link_type: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    event: Mapped["ContactGroupEvent"] = relationship(back_populates="links")

    def __repr__(self) -> str:
        return f"ContactGroupEventLink(id={self.id!r}, event_id={self.event_id!r}, link_type={self.link_type!r})"


class ContactChangeLog(Base):
    """Append-only audit trail for a contact: how it was created/updated and
    why — 'manual_edit' (UI), 'google_import' (google_contacts_import.py),
    'whatsapp_analysis' (whatsapp_neighbor_profiles.py), 'linkedin_analysis'
    (a confirmed ContactLookupResult promoted into contact_links),
    'osint_lookup', 'other'. changed_fields lists which contact fields or related collections
    changed in this event (diffed by the caller before commit); note is an
    optional free-text reason. Deliberately NOT full row versioning —
    contacts.updated_at remains the cheap "last touched" timestamp, this
    table is the readable trail behind it.
    """

    __tablename__ = "contact_change_log"
    __table_args__ = (
        CheckConstraint(
            "source IN ('manual_edit', 'google_import', 'linkedin_analysis', "
            "'whatsapp_analysis', 'osint_lookup', 'other')",
            name="ck_contact_change_log_source",
        ),
        Index("idx_contact_change_log_contact", "contact_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    changed_fields: Mapped[list[str]] = mapped_column(
        ARRAY(String(50)), nullable=False, server_default=sa_text("'{}'"),
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])

    def __repr__(self) -> str:
        return (
            f"ContactChangeLog(id={self.id!r}, contact_id={self.contact_id!r}, "
            f"source={self.source!r}, changed_fields={self.changed_fields!r})"
        )


# The pre-11d before_flush hook that auto-created `sources` rows for
# Document.source strings is gone: discovery-source resolution is explicit
# now — every writer goes through Document.set_discovery_source(), which
# auto-creates unknown names via DiscoverySource.ensure().


class ContactAlternateName(Base):
    """Alternate or former names in the private contact book."""

    __tablename__ = "contact_alternate_names"
    __table_args__ = (
        CheckConstraint("name_kind IN ('maiden_name', 'former_name', 'other')",
                        name="ck_contact_alternate_names_kind"),
        Index("idx_contact_alternate_names_contact", "contact_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(Text, nullable=False)
    name_kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="former_name")
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id], back_populates="alternate_names")

    def __repr__(self) -> str:
        return f"ContactAlternateName(id={self.id!r}, contact_id={self.contact_id!r}, name={self.name!r})"


class ContactEducation(Base):
    """Education entries in the private contact book."""

    __tablename__ = "contact_education"
    __table_args__ = (
        CheckConstraint("degree IN ('bachelor', 'engineer', 'master', 'doctor', 'other')",
                        name="ck_contact_education_degree"),
        CheckConstraint("end_date >= start_date", name="ck_contact_education_dates"),
        Index("idx_contact_education_contact", "contact_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    fact_slot_id: Mapped[int | None] = mapped_column(ForeignKey("contact_fact_slots.id", ondelete="SET NULL"), unique=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    institution: Mapped[str] = mapped_column(String(255), nullable=False)
    field_of_study: Mapped[str | None] = mapped_column(String(255))
    degree: Mapped[str | None] = mapped_column(String(20))
    start_date: Mapped[datetime.date | None] = mapped_column(Date)
    end_date: Mapped[datetime.date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    contact: Mapped["Contact"] = relationship(foreign_keys=[contact_id])


class ContactFactSource(Base):
    __tablename__ = "contact_fact_sources"
    __table_args__ = (CheckConstraint("default_priority BETWEEN 0 AND 100", name="ck_contact_fact_source_priority"),)

    key: Mapped[str] = mapped_column(String(30), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(100))
    default_priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())

    def __repr__(self) -> str:
        return f"ContactFactSource(key={self.key!r})"


class ContactFactAttribute(Base):
    __tablename__ = "contact_fact_attributes"
    __table_args__ = (CheckConstraint("cardinality IN ('single', 'many')", name="ck_contact_fact_attribute_cardinality"),)

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    cardinality: Mapped[str] = mapped_column(String(10), nullable=False)
    min_auto_priority: Mapped[int] = mapped_column(SmallInteger, server_default=sa_text("0"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())

    def __repr__(self) -> str:
        return f"ContactFactAttribute(key={self.key!r})"


class ContactFactSourcePolicy(Base):
    __tablename__ = "contact_fact_source_policies"
    __table_args__ = (CheckConstraint("priority BETWEEN 0 AND 100", name="ck_contact_fact_policy_priority"),)

    source_key: Mapped[str] = mapped_column(ForeignKey("contact_fact_sources.key"), primary_key=True)
    attribute_key: Mapped[str] = mapped_column(ForeignKey("contact_fact_attributes.key"), primary_key=True)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    def __repr__(self) -> str:
        return f"ContactFactSourcePolicy(source_key={self.source_key!r}, attribute_key={self.attribute_key!r})"


class ContactFactSlot(Base):
    __tablename__ = "contact_fact_slots"
    __table_args__ = (
        UniqueConstraint("contact_id", "attribute_key", "item_key", name="uq_contact_fact_slots_item"),
        Index("idx_contact_fact_slots_contact_attribute", "contact_id", "attribute_key"),
        CheckConstraint("resolution_mode IN ('auto', 'pinned', 'suppressed')", name="ck_contact_fact_slot_mode"),
        ForeignKeyConstraint(
            ["id", "selected_assertion_id"], ["contact_fact_assertions.slot_id", "contact_fact_assertions.id"],
            name="fk_contact_fact_slots_selected_assertion", use_alter=True,
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement="ignore_fk")
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    attribute_key: Mapped[str] = mapped_column(ForeignKey("contact_fact_attributes.key"))
    item_key: Mapped[str] = mapped_column(String(100), nullable=False)
    resolution_mode: Mapped[str] = mapped_column(String(20), server_default="auto")
    selected_assertion_id: Mapped[int | None] = mapped_column(Integer)
    decision_by: Mapped[str | None] = mapped_column(String(100))
    decision_note: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())

    def __repr__(self) -> str:
        return f"ContactFactSlot(id={self.id!r}, attribute_key={self.attribute_key!r})"


class ContactFactAssertion(Base):
    __tablename__ = "contact_fact_assertions"
    __table_args__ = (
        UniqueConstraint("slot_id", "id", name="uq_contact_fact_assertions_slot_id"),
        Index("idx_contact_fact_assertions_slot_status_source", "slot_id", "status", "source_key"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_contact_fact_assertion_confidence"),
        CheckConstraint("status IN ('candidate', 'confirmed', 'rejected', 'superseded')", name="ck_contact_fact_assertion_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("contact_fact_slots.id", ondelete="CASCADE"))
    source_key: Mapped[str] = mapped_column(ForeignKey("contact_fact_sources.key"))
    source_record_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    asserted_by: Mapped[str | None] = mapped_column(String(100))
    value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, server_default=sa_text("1"))
    confidence: Mapped[decimal.Decimal | None] = mapped_column(Numeric(4, 3))
    status: Mapped[str] = mapped_column(String(20), server_default="candidate")
    evidence_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    review_note: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())

    def __repr__(self) -> str:
        return f"ContactFactAssertion(id={self.id!r}, slot_id={self.slot_id!r}, source_key={self.source_key!r})"


class ContactDuplicateDismissal(Base):
    """Rejected duplicate pair, stored with the smaller id first (canonical ordering).

    The same pair stays dismissed regardless of detection query ordering.
    """

    __tablename__ = "contact_duplicate_dismissals"
    __table_args__ = (
        CheckConstraint("contact_id_a < contact_id_b", name="ck_contact_duplicate_dismissals_order"),
        UniqueConstraint("contact_id_a", "contact_id_b"),
        Index("idx_contact_duplicate_dismissals_a", "contact_id_a"),
        Index("idx_contact_duplicate_dismissals_b", "contact_id_b"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id_a: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    contact_id_b: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    dismissed_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class ChatConversation(Base):
    """One imported chat/group (currently WhatsApp only) — a lightweight
    watermark row so a repeat export of the same chat imports incrementally
    instead of re-scanning the whole history. ``chat_key`` is the stable
    identity across repeat exports (WhatsApp reuses a display name across
    "Czat ogólny", "Czat ogólny (1)", ... exports of the same group), chosen
    by the operator at first import via ``imports/whatsapp_chat_import.py``'s
    ``--chat-key``.
    """

    __tablename__ = "chat_conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'whatsapp'"))
    chat_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    last_imported_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    def __repr__(self) -> str:
        return f"ChatConversation(id={self.id!r}, chat_key={self.chat_key!r})"


class ChatMessage(Base):
    """One message from a full chat log import (currently WhatsApp only,
    imports/whatsapp_chat_import.py) — distinct from Contact.whatsapp_profile
    (whatsapp_neighbor_profiles.py), which stores LLM-distilled facts about a
    person rather than raw message history. Deliberately its own table, not
    a Document: private multi-participant correspondence is not library
    content (see the storage note on whatsapp_neighbor_profiles.py for the
    same reasoning about not creating synthetic Documents here).

    WhatsApp's own export format has no stable message id, so ``dedup_hash``
    (sha256 of chat_key+sender_name_raw+sent_at+content/media filename) is
    the only way to make a repeat export of overlapping history idempotent.

    ``contact_id`` is resolve-only (``library.whatsapp_parser.find_contact``)
    — this import never creates a Contact for a sender it doesn't already
    know, unlike whatsapp_neighbor_profiles.py which does that deliberately
    for its neighbor-profile use case.
    """

    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(
            "message_type IN ('text', 'image', 'video', 'audio', 'document', "
            "'contact_card', 'sticker', 'system', 'deleted')",
            name="ck_chat_messages_message_type",
        ),
        Index("idx_chat_messages_conversation_sent_at", "conversation_id", "sent_at"),
        Index("idx_chat_messages_contact", "contact_id"),
        # WhatsApp's own id is the identity of a synced message; NULLs (TXT imports) never collide.
        Index("uq_chat_messages_wa_identity", "wa_chat_jid", "wa_message_id", unique=True),
        Index("idx_chat_messages_media_pending", "media_status", "media_next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False,
    )
    sender_name_raw: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))
    sent_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    message_type: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    media_storage_key: Mapped[str | None] = mapped_column(Text)
    media_original_filename: Mapped[str | None] = mapped_column(Text)
    media_mime_type: Mapped[str | None] = mapped_column(String(100))
    media_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    dedup_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    # Live sync (library/whatsapp_sync_service.py). A row written by the TXT/ZIP importer has
    # source='import' and no wa_* identity; a synced row is identified by WhatsApp's own ids.
    source: Mapped[str] = mapped_column(String(10), nullable=False, server_default=sa_text("'import'"))
    wa_chat_jid: Mapped[str | None] = mapped_column(String(128))
    wa_message_id: Mapped[str | None] = mapped_column(String(128))
    wa_sender_jid: Mapped[str | None] = mapped_column(String(128))
    wa_sender_alt_jid: Mapped[str | None] = mapped_column(String(128))
    is_from_me: Mapped[bool | None] = mapped_column(Boolean)
    edited_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    deleted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    # pending | downloaded | unavailable | error; NULL = the row has no attachment to fetch.
    media_status: Mapped[str | None] = mapped_column(String(12))
    media_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    media_next_attempt_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    media_error: Mapped[str | None] = mapped_column(String(200))

    conversation: Mapped["ChatConversation"] = relationship(foreign_keys=[conversation_id])
    contact: Mapped["Contact | None"] = relationship(foreign_keys=[contact_id])

    def __repr__(self) -> str:
        return (
            f"ChatMessage(id={self.id!r}, conversation_id={self.conversation_id!r}, "
            f"sender_name_raw={self.sender_name_raw!r}, sent_at={self.sent_at!r})"
        )


class WhatsappSyncChat(Base):
    """A WhatsApp chat the bridge has seen, with the owner's explicit choice whether to
    archive it. Nothing is imported until ``enabled`` is set; ``cursor_seq`` is the last
    bridge journal sequence stored durably for this chat (per-chat, so enabling a chat
    later still reads whatever the bridge buffered for it)."""

    __tablename__ = "whatsapp_sync_chats"
    __table_args__ = (Index("idx_whatsapp_sync_chats_enabled", "enabled"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    jid: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False, server_default=sa_text("''"))
    is_group: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("chat_conversations.id", ondelete="SET NULL"))
    cursor_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=sa_text("0"))
    buffered_events: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    last_message_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_synced_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    conversation: Mapped["ChatConversation | None"] = relationship(foreign_keys=[conversation_id])


class WhatsappGroup(Base):
    """Last accepted membership snapshot of a WhatsApp group or community."""

    __tablename__ = "whatsapp_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    jid: Mapped[str] = mapped_column(String(128), unique=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    is_community: Mapped[bool] = mapped_column(Boolean, default=False)
    parent_jid: Mapped[str | None] = mapped_column(String(128))
    is_announce: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default_sub: Mapped[bool] = mapped_column(Boolean, default=False)
    participant_count: Mapped[int] = mapped_column(Integer, default=0)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("chat_conversations.id", ondelete="SET NULL"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    first_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    last_synced_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    baseline_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)


class WhatsappGroupMember(Base):
    __tablename__ = "whatsapp_group_members"
    __table_args__ = (UniqueConstraint("group_id", "member_key", name="uq_whatsapp_group_member"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_groups.id", ondelete="CASCADE"))
    member_key: Mapped[str] = mapped_column(String(128))
    jid: Mapped[str] = mapped_column(String(128))
    lid: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(30))
    display_name: Mapped[str] = mapped_column(String(255), default="")
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_super_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    left_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"))


class WhatsappGroupMemberEvent(Base):
    __tablename__ = "whatsapp_group_member_events"
    __table_args__ = (
        CheckConstraint("event_type IN ('join', 'leave')", name="ck_whatsapp_group_event_type"),
        Index("idx_whatsapp_group_events_detected", "group_id", sa_text("detected_at DESC")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_groups.id", ondelete="CASCADE"))
    member_key: Mapped[str] = mapped_column(String(128))
    event_type: Mapped[str] = mapped_column(String(5))
    phone: Mapped[str | None] = mapped_column(String(30))
    display_name: Mapped[str] = mapped_column(String(255), default="")
    detected_at: Mapped[datetime.datetime] = mapped_column(DateTime)
    previous_synced_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)


class WhatsappSyncState(Base):
    """Single row (id=1): what the last sync cycle learned about the bridge."""

    __tablename__ = "whatsapp_sync_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    connection_state: Mapped[str] = mapped_column(String(20), nullable=False, server_default=sa_text("'unknown'"))
    needs_pairing: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    bridge_reachable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("FALSE"))
    account_jid: Mapped[str | None] = mapped_column(String(128))
    bridge_epoch: Mapped[str | None] = mapped_column(String(64))
    bridge_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_success_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(String(500))
    last_error_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class NarrativeSet(Base):
    """A documented set of narratives pushed by one actor (state, company, movement).

    kind: state_propaganda | disinformation | lobbying | marketing. ``source_url``
    must point to the independent analysis the narratives were taken from; a set
    without a documented source is not comparable with the others.
    """

    __tablename__ = "narrative_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    source_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    narratives: Mapped[list["Narrative"]] = relationship(
        back_populates="narrative_set", cascade="all, delete-orphan", order_by="Narrative.code",
    )


class Narrative(Base):
    """One narrative (thesis). ``description`` is sent to the classifier as the question."""

    __tablename__ = "narratives"
    __table_args__ = (UniqueConstraint("set_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("narrative_sets.id", ondelete="CASCADE"), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    narrative_set: Mapped["NarrativeSet"] = relationship(back_populates="narratives")


class DocumentNarrativeScore(Base):
    """Classifier match of a document (or one of its chunks) with a narrative.

    ``probability`` is a model score for "the text touches this thesis", not a
    verdict on intent; ``review`` records the human call: promotes (repeats the
    thesis) | describes (analyses or debunks it) | unrelated.
    """

    __tablename__ = "document_narrative_scores"
    __table_args__ = (
        UniqueConstraint("document_id", "narrative_id", "model"),
        Index("idx_document_narrative_scores_narrative", "narrative_id", "probability"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    narrative_id: Mapped[int] = mapped_column(ForeignKey("narratives.id", ondelete="CASCADE"), nullable=False)
    model: Mapped[str] = mapped_column(String(60), nullable=False)
    probability: Mapped[decimal.Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    confidence: Mapped[decimal.Decimal | None] = mapped_column(Numeric(4, 3))
    review: Mapped[str | None] = mapped_column(String(20))
    scored_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class Country(Base):
    """A state-like entity relations are recorded between (ADR-033).

    Frozen seed of ``library/country_gazetteer.py``; ``iso3`` is NULL for Kosovo
    (no official code), ``map_code`` keys ``public/geo/world-countries.geo.json``.
    """

    __tablename__ = "countries"
    __table_args__ = (
        CheckConstraint("entity_kind IN ('state', 'disputed', 'territory', 'historical')", name="ck_countries_kind"),
        CheckConstraint("valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
                        name="ck_countries_dates"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    name_pl: Mapped[str] = mapped_column(String(120), nullable=False)
    iso3: Mapped[str | None] = mapped_column(String(3), unique=True)
    map_code: Mapped[str | None] = mapped_column(String(3), unique=True)
    entity_kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="state")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    aliases: Mapped[list[str] | None] = mapped_column(JSON)
    valid_from: Mapped[datetime.date | None] = mapped_column(Date)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    valid_from_precision: Mapped[str | None] = mapped_column(String(5))
    valid_to_precision: Mapped[str | None] = mapped_column(String(5))

    def __repr__(self) -> str:
        return f"Country(id={self.id!r}, slug={self.slug!r})"


class GeoEventKind(Base):
    """Dictionary of event kinds (election, outage, product_launch, ...)."""

    __tablename__ = "geo_event_kinds"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100", default=100)


class GeoEventRole(Base):
    """Dictionary of participant roles (actor, target, host, winner, ...); a dictionary, not a CHECK."""

    __tablename__ = "geo_event_roles"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    label: Mapped[str] = mapped_column(String(40), nullable=False)


class GeoEvent(Base):
    """A world event: optional date and range, optional countries, organizations and persons, aliases, sources.

    The canonical, cross-document event (ADR-034). Countries are not required: a software outage or a product
    launch is an event too. ``geo_events`` keeps its name because ADR-033 rows and foreign keys point at it.
    """

    __tablename__ = "geo_events"

    review_prompt_versions: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    __table_args__ = (
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_geo_events_status"),
        CheckConstraint("date_precision IN ('day', 'month', 'year', 'unknown')", name="ck_geo_events_precision"),
        CheckConstraint("event_date_end IS NULL OR event_date_end >= event_date", name="ck_geo_events_dates"),
        CheckConstraint("(event_date IS NULL) = (date_precision = 'unknown')", name="ck_geo_events_unknown_date"),
        CheckConstraint(
            "end_date_precision IS NULL OR end_date_precision IN ('day', 'month', 'year')",
            name="ck_geo_events_end_precision",
        ),
        CheckConstraint("NOT (is_ongoing AND event_date_end IS NOT NULL)", name="ck_geo_events_ongoing"),
        CheckConstraint("parent_id IS NULL OR (parent_id <> id AND NOT is_series)", name="ck_geo_events_parent"),
        Index("ix_geo_events_parent_id", "parent_id"),
        Index("idx_geo_events_status_date", "status", "event_date"),
        Index("idx_geo_events_kind_date", "kind", "event_date"),
        Index("uq_geo_events_dedup_key", "dedup_key", unique=True, postgresql_where=sa_text("dedup_key IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    event_date: Mapped[datetime.date | None] = mapped_column(Date)
    event_date_end: Mapped[datetime.date | None] = mapped_column(Date)
    date_precision: Mapped[str] = mapped_column(String(10), nullable=False, server_default="day")
    end_date_precision: Mapped[str | None] = mapped_column(String(10))
    # A process that has started and not ended yet; an unknown end is not the same as a point event.
    is_ongoing: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    kind: Mapped[str] = mapped_column(
        String(30), ForeignKey("geo_event_kinds.code", ondelete="RESTRICT"), nullable=False, server_default="other",
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="proposed")
    detection_method: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    dedup_key: Mapped[str | None] = mapped_column(String(64))
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Event families (ADR-034): a series has editions ("Szczyt G20" -> the 2026 summit), an event has stages.
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("geo_events.id", ondelete="SET NULL"))
    is_series: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))

    parent: Mapped["GeoEvent | None"] = relationship(back_populates="children", remote_side="GeoEvent.id")
    children: Mapped[list["GeoEvent"]] = relationship(back_populates="parent", passive_deletes=True)
    participants: Mapped[list["GeoEventParticipant"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin",
    )
    organizations: Mapped[list["GeoEventOrganization"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin",
    )
    persons: Mapped[list["GeoEventPerson"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin",
    )
    aliases: Mapped[list["GeoEventAlias"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin",
    )
    sources: Mapped[list["GeoEventSource"]] = relationship(
        back_populates="event", cascade="all, delete-orphan", lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"GeoEvent(id={self.id!r}, date={self.event_date!r}, status={self.status!r})"


class GeoEventParticipant(Base):
    __tablename__ = "geo_event_participants"
    __table_args__ = (
        UniqueConstraint("event_id", "country_id", "role", name="uq_geo_event_participants"),
        Index("idx_geo_event_participants_country", "country_id", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    country_id: Mapped[int] = mapped_column(ForeignKey("countries.id", ondelete="RESTRICT"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), ForeignKey("geo_event_roles.code", ondelete="RESTRICT"), nullable=False)

    event: Mapped["GeoEvent"] = relationship(back_populates="participants")
    country: Mapped["Country"] = relationship(lazy="joined")


class GeoEventOrganization(Base):
    """An organization taking part in an event (WHO declaring a pandemic, a company behind an outage)."""

    __tablename__ = "geo_event_organizations"
    __table_args__ = (
        UniqueConstraint("event_id", "organization_id", "role", name="uq_geo_event_organizations"),
        Index("idx_geo_event_organizations_org", "organization_id", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), ForeignKey("geo_event_roles.code", ondelete="RESTRICT"), nullable=False)

    event: Mapped["GeoEvent"] = relationship(back_populates="organizations")
    organization: Mapped["Organization"] = relationship(lazy="joined")


class GeoEventPerson(Base):
    """A person taking part in an event (a candidate, a speaker, the author of a decision)."""

    __tablename__ = "geo_event_persons"
    __table_args__ = (
        UniqueConstraint("event_id", "person_id", "role", name="uq_geo_event_persons"),
        Index("idx_geo_event_persons_person", "person_id", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    person_id: Mapped[int] = mapped_column(ForeignKey("persons.id", ondelete="RESTRICT"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), ForeignKey("geo_event_roles.code", ondelete="RESTRICT"), nullable=False)

    event: Mapped["GeoEvent"] = relationship(back_populates="persons")
    person: Mapped["Person"] = relationship(lazy="joined")


class GeoEventAlias(Base):
    """A name an event is known by. ``name_key`` is the identity (NFC, spaces, casefold); ``search_key`` folds
    accents and punctuation for trigram search and carries no identity."""

    __tablename__ = "geo_event_aliases"
    __table_args__ = (
        UniqueConstraint("event_id", "name_key", name="uq_geo_event_aliases"),
        CheckConstraint("name_key <> ''", name="ck_geo_event_aliases_key"),
        Index("idx_geo_event_aliases_name_key", "name_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    search_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    event: Mapped["GeoEvent"] = relationship(back_populates="aliases")


class GeoEventMentionLink(Base):
    """The reader's decision that a named-event mention of a document means a registry event.

    ``document_entities`` rows (entity_type ``eventName``) are rebuilt on every NER refresh, so the decision is
    keyed by (document, normalized name), not by the row. ``rejected`` is remembered so the same suggestion is
    not made again.
    """

    __tablename__ = "geo_event_mention_links"
    __table_args__ = (
        UniqueConstraint("document_id", "name_key", "event_id", name="uq_geo_event_mention_links"),
        CheckConstraint("status IN ('confirmed', 'rejected')", name="ck_geo_event_mention_links_status"),
        Index("idx_geo_event_mention_links_event", "event_id", "status"),
        Index("idx_geo_event_mention_links_name", "name_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class GeoEventSource(Base):
    """A document passage reporting a geo event; RESTRICT keeps the grounds of confirmed assessments."""

    __tablename__ = "geo_event_sources"
    __table_args__ = (
        UniqueConstraint("event_id", "document_id", "content_hash", name="uq_geo_event_sources"),
        CheckConstraint("stance IN ('supports', 'disputes')", name="ck_geo_event_sources_stance"),
        Index("idx_geo_event_sources_document", "document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="CASCADE"), nullable=False)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="RESTRICT"), nullable=False)
    anchor_quote: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    stance: Mapped[str] = mapped_column(String(20), nullable=False, server_default="supports")
    # Where the passage came from; keep the registry source if the timeline row is explicitly deleted.
    document_event_id: Mapped[int | None] = mapped_column(ForeignKey("document_events.id", ondelete="SET NULL"))
    # Where the quote sits in ``documents.text``: chapter as ``/ner/:id`` numbers it (0 = preamble) and character
    # offset. NULL = not located (see ``library/geo_event_source_anchor.py``).
    chapter_position: Mapped[int | None] = mapped_column(Integer)
    char_offset: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    event: Mapped["GeoEvent"] = relationship(back_populates="sources")


class CountryRelationAssessment(Base):
    """``from`` country's stance toward ``to`` country on one axis over [valid_from, valid_to).

    Only ``confirmed`` rows reach the map; an exclusion constraint keeps confirmed periods of one
    (from, to, axis) from overlapping (see migration d7e1a4b9c205).
    """

    __tablename__ = "country_relation_assessments"
    __table_args__ = (
        CheckConstraint("from_country_id <> to_country_id", name="ck_country_relation_distinct"),
        CheckConstraint("axis IN ('political', 'security')", name="ck_country_relation_axis"),
        CheckConstraint("score BETWEEN -2 AND 2", name="ck_country_relation_score"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_country_relation_confidence"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="ck_country_relation_period"),
        CheckConstraint(
            "status IN ('proposed', 'confirmed', 'rejected')", name="ck_country_relation_status",
        ),
        Index("idx_country_relation_from", "from_country_id", "axis", "valid_from"),
        Index("idx_country_relation_to", "to_country_id", "axis", "valid_from"),
        Index("idx_country_relation_status", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    from_country_id: Mapped[int] = mapped_column(ForeignKey("countries.id", ondelete="RESTRICT"), nullable=False)
    to_country_id: Mapped[int] = mapped_column(ForeignKey("countries.id", ondelete="RESTRICT"), nullable=False)
    axis: Mapped[str] = mapped_column(String(20), nullable=False)
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    confidence: Mapped[decimal.Decimal] = mapped_column(Numeric(3, 2), nullable=False, server_default="0.50")
    valid_from: Mapped[datetime.date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    review_due_at: Mapped[datetime.date | None] = mapped_column(Date)
    rationale: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="proposed")
    detection_method: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    supersedes_id: Mapped[int | None] = mapped_column(
        ForeignKey("country_relation_assessments.id", ondelete="SET NULL"),
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    from_country: Mapped["Country"] = relationship(foreign_keys=[from_country_id], lazy="joined")
    to_country: Mapped["Country"] = relationship(foreign_keys=[to_country_id], lazy="joined")
    evidence: Mapped[list["CountryRelationEvidence"]] = relationship(
        back_populates="assessment", cascade="all, delete-orphan", lazy="selectin",
    )

    def __repr__(self) -> str:
        return (
            f"CountryRelationAssessment(id={self.id!r}, {self.from_country_id!r}->{self.to_country_id!r}, "
            f"axis={self.axis!r}, score={self.score!r}, status={self.status!r})"
        )


class CountryRelationEvidence(Base):
    __tablename__ = "country_relation_evidence"
    __table_args__ = (
        UniqueConstraint("assessment_id", "event_id", name="uq_country_relation_evidence"),
        CheckConstraint("stance IN ('supports', 'contradicts')", name="ck_country_relation_evidence_stance"),
        CheckConstraint("evidence_kind IN ('direct', 'context')", name="ck_country_relation_evidence_kind"),
        Index("idx_country_relation_evidence_event", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    assessment_id: Mapped[int] = mapped_column(
        ForeignKey("country_relation_assessments.id", ondelete="CASCADE"), nullable=False,
    )
    # RESTRICT: deleting an event must not silently remove the grounds of a confirmed assessment.
    event_id: Mapped[int] = mapped_column(ForeignKey("geo_events.id", ondelete="RESTRICT"), nullable=False)
    stance: Mapped[str] = mapped_column(String(20), nullable=False, server_default="supports")
    # direct: the event names both countries of the assessment; context: background only, never a justification.
    evidence_kind: Mapped[str] = mapped_column(String(10), nullable=False, server_default="direct")

    assessment: Mapped["CountryRelationAssessment"] = relationship(back_populates="evidence")
    event: Mapped["GeoEvent"] = relationship(lazy="joined")


class CountryDetectionRun(Base):
    """Country tagging input, raw LLM exchange and resulting added tags."""

    __tablename__ = "country_detection_runs"
    __table_args__ = (Index("ix_country_detection_runs_document_created", "document_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"))
    analysis_run_id: Mapped[int | None] = mapped_column(BigInteger)
    trigger: Mapped[str] = mapped_column(String(30))
    text_source: Mapped[str] = mapped_column(String(20))
    text_chars: Mapped[int] = mapped_column(Integer)
    threshold: Mapped[int] = mapped_column(Integer)
    llm_called: Mapped[bool] = mapped_column(Boolean)
    llm_model: Mapped[str | None] = mapped_column(String(100))
    llm_prompt: Mapped[str | None] = mapped_column(Text)
    llm_response: Mapped[str | None] = mapped_column(Text)
    llm_usage_log_id: Mapped[int | None] = mapped_column(BigInteger)
    llm_error: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    tags_before: Mapped[str | None] = mapped_column(Text)
    tags_added: Mapped[list] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class CountryTagDecision(Base):
    """One final decision per country candidate in a detection run."""

    __tablename__ = "country_tag_decisions"
    __table_args__ = (Index("ix_country_tag_decisions_detection_run_id", "detection_run_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    detection_run_id: Mapped[int] = mapped_column(ForeignKey("country_detection_runs.id", ondelete="CASCADE"))
    country_slug: Mapped[str] = mapped_column(String(60))
    country_name: Mapped[str] = mapped_column(String(100))
    mention_count: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(30))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    snippets: Mapped[list | None] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class Concept(Base):
    """A concept, ideology or term worth remembering ("Ciemne oświecenie"): the canonical registry entry that
    manual ``conceptName`` mentions of documents are linked to (``ConceptMentionLink``)."""

    __tablename__ = "concepts"
    __table_args__ = (CheckConstraint("trim(name) <> ''", name="ck_concepts_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    aliases: Mapped[list["ConceptAlias"]] = relationship(
        back_populates="concept", cascade="all, delete-orphan", order_by="ConceptAlias.id"
    )


class ConceptAlias(Base):
    """A name a concept is known by. ``name_key`` is the identity (NFC, spaces, casefold); ``search_key`` folds
    accents and punctuation for trigram search and carries no identity. ``expansion_lang`` marks the row that
    holds the Polish or English expansion of an abbreviation; the API shows it as its own field, not as an alias."""

    __tablename__ = "concept_aliases"
    __table_args__ = (
        UniqueConstraint("concept_id", "name_key", name="uq_concept_aliases"),
        UniqueConstraint("concept_id", "expansion_lang", name="uq_concept_aliases_expansion"),
        CheckConstraint("name_key <> ''", name="ck_concept_aliases_key"),
        CheckConstraint("expansion_lang IN ('pl', 'en')", name="ck_concept_aliases_expansion_lang"),
        Index("idx_concept_aliases_name_key", "name_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    search_key: Mapped[str] = mapped_column(Text, nullable=False)
    expansion_lang: Mapped[str | None] = mapped_column(String(2))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    concept: Mapped["Concept"] = relationship(back_populates="aliases")


class ConceptMentionLink(Base):
    """The reader's decision that a ``conceptName`` mention of a document means a registry concept.

    ``document_entities`` rows are rebuilt on every NER refresh, so the decision is keyed by (document,
    normalized name), not by the row. ``rejected`` is remembered so the same suggestion is not made again.
    """

    __tablename__ = "concept_mention_links"
    __table_args__ = (
        UniqueConstraint("document_id", "name_key", "concept_id", name="uq_concept_mention_links"),
        CheckConstraint("status IN ('confirmed', 'rejected')", name="ck_concept_mention_links_status"),
        Index("idx_concept_mention_links_concept", "concept_id", "status"),
        Index("idx_concept_mention_links_name", "name_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class Product(Base):
    """A product or system ("Aster 30"): the canonical registry entry that ``productName`` mentions are linked to
    (``ProductMentionLink``). ``parent_id`` builds a product family, e.g. Aster -> Aster 30 -> Block 1NT."""

    __tablename__ = "products"
    __table_args__ = (CheckConstraint("trim(name) <> ''", name="ck_products_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True)
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    aliases: Mapped[list["ProductAlias"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", order_by="ProductAlias.id"
    )


class ProductAlias(Base):
    """A name a product is known by. ``name_key`` is the identity (NFC, spaces, casefold); ``search_key`` folds
    accents and punctuation for trigram search and carries no identity."""

    __tablename__ = "product_aliases"
    __table_args__ = (
        UniqueConstraint("name_key", name="uq_product_aliases"),
        CheckConstraint("name_key <> ''", name="ck_product_aliases_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    search_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    product: Mapped["Product"] = relationship(back_populates="aliases")


class ProductMentionLink(Base):
    """The reader's decision that a ``productName`` mention of a document means a registry product.

    ``document_entities`` rows are rebuilt on every NER refresh, so the decision is keyed by (document,
    normalized name), not by the row. ``rejected`` is remembered so the same suggestion is not made again.
    """

    __tablename__ = "product_mention_links"
    __table_args__ = (
        UniqueConstraint("document_id", "name_key", "product_id", name="uq_product_mention_links"),
        CheckConstraint("status IN ('confirmed', 'rejected')", name="ck_product_mention_links_status"),
        Index("idx_product_mention_links_product", "product_id", "status"),
        Index("idx_product_mention_links_name", "name_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="confirmed")
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class EntityRelation(Base):
    """Global, human-reviewed relation; ownership of a projection is explicit."""

    __tablename__ = "entity_relations"
    __table_args__ = (
        CheckConstraint("(CASE WHEN subject_person_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN subject_organization_id IS NULL THEN 0 ELSE 1 END) = 1",
                        name="ck_entity_relations_subject"),
        CheckConstraint("(CASE WHEN object_person_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN object_organization_id IS NULL THEN 0 ELSE 1 END + "
                        "CASE WHEN object_country_slug IS NULL THEN 0 ELSE 1 END) = 1",
                        name="ck_entity_relations_object"),
        CheckConstraint("valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
                        name="ck_entity_relations_dates"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_entity_relations_status"),
        CheckConstraint("detection_method IN ('llm', 'wikidata', 'manual')", name="ck_entity_relations_method"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    subject_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    subject_organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    object_person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="CASCADE"), index=True)
    object_organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    object_country_slug: Mapped[str | None] = mapped_column(String(80), index=True)
    relation: Mapped[str] = mapped_column(String(40))
    title: Mapped[str | None] = mapped_column(String(200))
    valid_from: Mapped[datetime.date | None] = mapped_column(Date)
    valid_to: Mapped[datetime.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="proposed", server_default="proposed", index=True)
    detection_method: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())
    decided_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    projected_table: Mapped[str | None] = mapped_column(String(40))
    projected_row_id: Mapped[int | None] = mapped_column(Integer)
    evidence: Mapped[list["EntityRelationEvidence"]] = relationship(cascade="all, delete-orphan")


class EntityRelationEvidence(Base):
    """Idempotent source passages; deleting a document preserves its evidence."""

    __tablename__ = "entity_relation_evidence"
    __table_args__ = (UniqueConstraint("relation_id", "content_hash", name="uq_entity_relation_evidence_hash"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    relation_id: Mapped[int] = mapped_column(ForeignKey("entity_relations.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), index=True)
    quote: Mapped[str | None] = mapped_column(Text)
    claim: Mapped[str | None] = mapped_column(String(30))
    source_url: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[str | None] = mapped_column(String(40))
    verification_prompt_version: Mapped[str | None] = mapped_column(String(64))
    verified: Mapped[bool | None] = mapped_column(Boolean)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, server_default=func.now())


class DocumentOfficeMention(Base):
    """An office surface form resolved for the time of its passage."""

    __tablename__ = "document_office_mentions"
    __table_args__ = (
        UniqueConstraint("document_id", "chapter_position", "mention_hash", name="uq_office_mention"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_office_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)
    chapter_position: Mapped[int] = mapped_column(Integer, nullable=False)
    phrase: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_quote: Mapped[str] = mapped_column(Text, nullable=False)
    mention_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    office_code: Mapped[str] = mapped_column(String(40), nullable=False)
    country_slug: Mapped[str | None] = mapped_column(String(80))
    manual_year: Mapped[int | None] = mapped_column(Integer)
    reference_year: Mapped[int | None] = mapped_column(Integer)
    reference_date: Mapped[datetime.date | None] = mapped_column(Date)
    time_basis: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    evidence: Mapped[str | None] = mapped_column(Text)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("persons.id", ondelete="SET NULL"))
    person_name: Mapped[str | None] = mapped_column(Text)
    wikidata_qid: Mapped[str | None] = mapped_column(String(20))
    candidates: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="proposed", server_default="proposed")
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class LlmCatalogProvider(Base):
    """Successful baseline and latest check outcome, independent for each provider."""

    __tablename__ = "llm_catalog_providers"
    provider: Mapped[str] = mapped_column(String(50), primary_key=True)
    baseline_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_checked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_success_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)


class LlmCatalogModel(Base):
    """Observed provider catalog; prices are per million tokens."""

    __tablename__ = "llm_catalog_models"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    first_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    last_seen_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    missing_since: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    deprecation_date: Mapped[datetime.date | None] = mapped_column(Date)
    input_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    output_price_per_million: Mapped[decimal.Decimal | None] = mapped_column(Numeric(12, 6))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    context_length: Mapped[int | None] = mapped_column(Integer)
    acknowledged_at: Mapped[datetime.datetime | None] = mapped_column(DateTime)
    __table_args__ = (UniqueConstraint("provider", "model_id", name="uq_llm_catalog_provider_model"),)


def _clear_review_prompt_version(row, value, previous, initiator):
    if value == previous or not row.review_prompt_versions:
        return
    field = initiator.key
    versions = dict(row.review_prompt_versions)
    if field == "tags":
        old_tags = previous if isinstance(previous, list) else ()
        retained = set(value or ()) & set(old_tags)
        versions = {key: label for key, label in versions.items()
                    if not key.startswith("tag:") or key[4:] in retained}
    else:
        versions.pop(field, None)
    row.review_prompt_versions = versions or None


for _model, _fields in (
    (DocumentEntity, ("description",)),
    (Person, ("canonical_name", "description", "long_description")),
    (Organization, ("description", "organization_type")),
    (Address, ("street", "building_number", "block_number", "apartment_number", "postal_code",
               "city", "country", "notes")),
    (PlaceProfile, ("note",)),
    (GeoEvent, ("title", "kind", "description", "event_date", "event_date_end", "is_ongoing")),
    (ToolRecommendation, ("description", "category", "tags")),
):
    for _field in _fields:
        event.listen(getattr(_model, _field), "set", _clear_review_prompt_version, active_history=True)


@event.listens_for(Document.text_md, "set", active_history=True)
def _clear_footnote_marker_decisions(row, value, previous, _initiator):
    if value != previous and row.footnote_marker_decisions:
        row.footnote_marker_decisions = None


@event.listens_for(DocumentImage.caption_text, "set", active_history=True)
def _clear_recipe_match_prompt_version(row, value, previous, _initiator):
    if value != previous and row.recipe_match_prompt_version:
        row.recipe_match_prompt_version = None
