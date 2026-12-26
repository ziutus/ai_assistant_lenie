"""Fill a document's empty author and publication date from its source HTML.

Deterministic (no LLM) and fill-only: a value that is already stored - typed by
a reviewer, sent by the client or taken from a feed - is never replaced. Since
nobody reviews these writes, only structured data is trusted and author names
that look like a publisher or a newsroom are dropped.
"""

from __future__ import annotations

import datetime as dt
import logging
import re

from library.article_metadata import extract_article_authors, extract_article_publication_date
from library.author_service import set_document_authors, split_author_names
from library.raw_html import source_html

logger = logging.getLogger(__name__)

_NOT_A_PERSON = re.compile(r"zobacz|artyku|dziennikarz|zespół|editors?\b|staff\b|team\b|admin\b|redakcj|redaktor|grupa|portal|serwis|agencj|wydawnictwo|media\b|://|@|\.pl\b|\.com\b", re.I)


def _is_person_name(name: str) -> bool:
    return 2 <= len(name.split()) <= 5 and len(name) <= 80 and not _NOT_A_PERSON.search(name)


def plan_metadata_from_html(doc, html: str | None = None) -> dict:
    """What would be filled: ``{"authors": [...], "published_on": date}`` (keys only when found)."""
    html = html or source_html(doc)
    if not isinstance(html, str) or "</" not in html:
        return {}
    url = getattr(doc, "url", "") or ""
    plan: dict = {}
    if not (getattr(doc, "byline", None) or "").strip():
        found = extract_article_authors(html, url, structured_only=True)
        authors = [name for name in split_author_names(", ".join(found)) if _is_person_name(name)]
        if authors:
            plan["authors"] = authors
    if getattr(doc, "published_on", None) is None:
        value = extract_article_publication_date(html, url, structured_only=True)
        if value:
            try:
                published_on = dt.date.fromisoformat(value)
            except ValueError:
                published_on = None
            if published_on and published_on <= dt.date.today() + dt.timedelta(days=1):
                plan["published_on"] = published_on
    return plan


def fill_metadata_from_html(session, doc, html: str | None = None) -> dict:
    """Apply :func:`plan_metadata_from_html` without committing.

    Never raises: missing metadata must not fail an import or an analysis.
    """
    try:
        plan = plan_metadata_from_html(doc, html)
        if not plan:
            return {}
        with session.begin_nested():
            if "authors" in plan:
                set_document_authors(session, doc, plan["authors"], method="html")
            if "published_on" in plan:
                doc.published_on = plan["published_on"]
                doc.published_on_method = "html"
        return plan
    except Exception:
        logger.exception("HTML metadata fill failed for document %s", getattr(doc, "id", None))
        return {}
