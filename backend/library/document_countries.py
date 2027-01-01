"""Standalone document country detection and country-tag presentation."""

from sqlalchemy import func, or_, select

from library import article_tagging
from library.country_gazetteer import slug_to_name
from library.db.models import Document, FeedItem, FeedSource
from library.document_prompt_provenance import add_country_tag_versions
from library.llm_usage.context import document_usage_context


def local_country_model() -> str | None:
    """Local LLM providers are planned, but none is available yet."""
    return None


def country_mode_status(session, doc=None) -> dict:
    from library.app_settings import country_llm_mode

    global_mode = country_llm_mode(session)
    document_mode = getattr(doc, "country_llm_mode", None)
    effective_mode = document_mode if document_mode is not None else global_mode
    local_available = local_country_model() is not None
    return dict(global_mode=global_mode, document_mode=document_mode, effective_mode=effective_mode,
                local_available=local_available,
                llm_will_be_used=effective_mode == "remote" or (effective_mode == "local" and local_available))


def auto_detect_document_countries(session, doc, text: str, trigger: str = "entity_enrichment") -> dict:
    """Add countries before person resolution; the job owns commit/rollback."""
    if countries_from_tags(doc.tags):
        return {"added": [], "reason": "existing country tags"}
    from library.country_detection_audit import record_detection
    from library.entity_service import apply_channel_glossary_text

    status = country_mode_status(session, doc)
    mode = status["effective_mode"]
    model = local_country_model() if mode == "local" else None
    if mode == "remote":
        model = article_tagging._tagging_model()
    reason = "Local country LLM unavailable; using no LLM" if mode == "local" and model is None else None
    text = apply_channel_glossary_text(session, doc.id, text)
    audit = {}
    tags_before = doc.tags
    with document_usage_context(doc.id):
        detected = article_tagging.extract_countries_hybrid(
            text, doc.title or "", audit=audit, use_llm=model is not None, model=model,
        )
    if reason:
        audit["llm"]["error"] = reason
    existing = list(dict.fromkeys(t.strip() for t in (doc.tags or "").split(",") if t.strip()))
    added = []
    for tag in detected:
        if tag.startswith("kraj-") and tag[5:] and tag not in existing:
            existing.append(tag)
            added.append(tag[5:])
    doc.tags = ",".join(existing)
    add_country_tag_versions(doc, audit, added)
    record_detection(session, doc.id, audit, trigger=trigger, text_source="document",
                     tags_before=tags_before, tags_added=added)
    return {"added": added, "reason": reason}



def channel_feeds(session, doc) -> list[FeedSource]:
    """Feeds the document came from: by its feed item, else a YouTube channel matching the byline."""
    feeds = session.scalars(
        select(FeedSource).join(FeedItem, FeedItem.feed_source_id == FeedSource.id)
        .where(FeedItem.document_id == doc.id)
    ).all()
    if not feeds and doc.byline:
        feeds = session.scalars(select(FeedSource).where(
            FeedSource.type == "youtube_channel",
            or_(func.lower(FeedSource.author_name) == doc.byline.lower(),
                func.lower(FeedSource.name) == doc.byline.lower()),
        )).all()
    return feeds


def detect_channel_countries(session, doc) -> None:
    """Detect for an opted-in channel; caller owns commit/rollback after saving captions."""
    if countries_from_tags(doc.tags):
        return
    feeds = channel_feeds(session, doc)
    if not any(feed.auto_detect_countries for feed in feeds):
        return
    from library.entity_text import document_ner_text

    text = document_ner_text(doc)
    if text.strip():
        auto_detect_document_countries(session, doc, text, trigger="channel_captions")
        session.commit()


def countries_from_tags(tags: str | None) -> list[dict[str, str]]:
    """Present country tags using the same bare slugs as the reader endpoints."""
    slugs = dict.fromkeys(
        tag.strip()[5:] for tag in (tags if isinstance(tags, str) else "").split(",")
        if tag.strip().startswith("kraj-") and tag.strip()[5:]
    )
    return [{"slug": slug, "name_pl": slug_to_name(slug) or slug} for slug in slugs]


DETECTION_TRIGGERS = ("detect_button", "combined_analysis")


def detect_document_countries(session, doc_id: int, trigger: str = "detect_button") -> dict:
    """Detect and merge countries without replacing any existing document tags.

    Reads the text NER reads (`document_ner_text`): advertisement, noise and source chapters of a transcript
    and a webpage's author block never produce a country tag.
    """
    from library.entity_text import document_ner_text

    if trigger not in DETECTION_TRIGGERS:
        raise ValueError(f"Unknown trigger: {trigger}")
    doc = Document.get_by_id(session, doc_id)
    if doc is None:
        raise LookupError("Document not found")
    text = document_ner_text(doc)
    if not text.strip():
        raise ValueError("Document has no text content")

    from library.entity_service import apply_channel_glossary_text

    # Channel euphemisms ("państwo z gwiazdką" = Izrael) are resolved on a copy of the text.
    text = apply_channel_glossary_text(session, doc_id, text)
    audit = {}
    tags_before = doc.tags
    with document_usage_context(doc_id):
        detected = article_tagging.extract_countries_hybrid(text, doc.title or "", audit=audit)
    existing = list(dict.fromkeys(t.strip() for t in (doc.tags or "").split(",") if t.strip()))
    seen = set(existing)
    added = []
    for tag in detected:
        if tag.startswith("kraj-") and tag[5:] and tag not in seen:
            existing.append(tag)
            seen.add(tag)
            added.append(tag[5:])
    doc.tags = ",".join(existing)
    add_country_tag_versions(doc, audit, added)
    countries = countries_from_tags(doc.tags)
    from library.country_detection_audit import record_detection

    detection_id = record_detection(session, doc_id, audit, trigger=trigger, text_source="document",
                                    tags_before=tags_before, tags_added=added)
    session.commit()
    return {"countries": countries, "added": added, "detection_id": detection_id}
