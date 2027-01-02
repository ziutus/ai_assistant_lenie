"""Deterministic article metadata extraction for supported news portals."""

import datetime as dt
import json
import re
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

_LOCAL_TIMEZONE = ZoneInfo("Europe/Warsaw")


def _is_wp_url(url: str) -> bool:
    """Grupa Wirtualna Polska portals sharing the same CMS byline widget."""
    host = (urlparse(url).hostname or "").lower()
    return (
        host == "wp.pl"
        or host.endswith(".wp.pl")
        or host == "o2.pl"
        or host.endswith(".o2.pl")
        or host == "money.pl"
        or host.endswith(".money.pl")
    )


def _is_onet_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "onet.pl" or host.endswith(".onet.pl")


# money.pl's "cauthor" value sometimes bakes in the "oprac." (opracowanie /
# compiled by) label that is otherwise rendered as a separate <span> next to
# the byline link, e.g. "oprac. Przemysław Ciszak" instead of just the name.
_AUTHOR_LABEL_PREFIX_RE = re.compile(r"^\s*oprac\.?\s*:?\s*", re.IGNORECASE)


def _strip_author_label_prefix(name: str) -> str:
    return _AUTHOR_LABEL_PREFIX_RE.sub("", name).strip()


def _as_types(value) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return {item for item in value if isinstance(item, str)}
    return set()


def _author_names(value, id_index: dict | None = None) -> list[str]:
    """Resolve author name(s) from a JSON-LD ``author`` field value.

    Some sites (e.g. gazeta.pl) put the author only as an ``@id`` reference
    (``{"@id": "https://.../autor/<id>"}``) inside the Article node, with the
    actual ``Person`` node (holding ``name``) listed separately in the same
    ``@graph``. ``id_index`` — a map of every ``@id`` seen on the page to its
    object — lets those references resolve to a real name instead of silently
    disappearing.
    """
    values = value if isinstance(value, list) else [value]
    names: list[str] = []
    for item in values:
        name = None
        if isinstance(item, dict):
            name = item.get("name")
            if not name and id_index:
                ref = item.get("@id")
                if isinstance(ref, str) and ref in id_index:
                    name = id_index[ref].get("name")
        elif isinstance(item, str):
            name = item
        if name and name.strip() and name.strip().casefold() not in {n.casefold() for n in names}:
            names.append(name.strip())
    return names


def _extract_onet_authors(html: str) -> list[str]:
    """Read the byline from the Article object, never every Person in @graph."""
    soup = BeautifulSoup(html, "html.parser")
    article_types = {"Article", "NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle"}
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        roots = payload if isinstance(payload, list) else [payload]
        for root in roots:
            if not isinstance(root, dict):
                continue
            objects = root.get("@graph", [root])
            if not isinstance(objects, list):
                objects = [objects]
            for obj in objects:
                if isinstance(obj, dict) and _as_types(obj.get("@type")) & article_types:
                    names = _author_names(obj.get("author"))
                    if names:
                        return names

    # Portal-specific fallback: only the compact byline immediately associated
    # with the story. Profile cards later on the page repeat the same people.
    names: list[str] = []
    for link in soup.select('a[href*="/autorzy/"]'):
        if link.find_parent(class_=lambda c: c and "author-xl" in " ".join(c if isinstance(c, list) else [c])):
            continue
        name = link.get_text(" ", strip=True)
        if name and name.casefold() not in {n.casefold() for n in names}:
            names.append(name)
        if len(names) >= 10:
            break
    return names


def _iter_jsonld_nodes(html: str):
    """Yield every JSON-LD node (flattened ``@graph``) found on the page."""
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        roots = payload if isinstance(payload, list) else [payload]
        for root in roots:
            if not isinstance(root, dict):
                continue
            objects = root.get("@graph", [root])
            if not isinstance(objects, list):
                objects = [objects]
            for obj in objects:
                if isinstance(obj, dict):
                    yield obj


def _jsonld_id_index(html: str) -> dict:
    """Map every node's ``@id`` to itself, to resolve ``{"@id": ...}``-only references
    (e.g. an Article's ``author`` pointing at a ``Person`` node listed elsewhere in
    the same ``@graph`` instead of embedding the name inline)."""
    return {
        obj["@id"]: obj for obj in _iter_jsonld_nodes(html)
        if isinstance(obj.get("@id"), str)
    }


def _article_jsonld_objects(html: str):
    """Yield JSON-LD objects describing the page's primary article."""
    article_types = {"Article", "NewsArticle", "ReportageNewsArticle", "AnalysisNewsArticle"}
    for obj in _iter_jsonld_nodes(html):
        if _as_types(obj.get("@type")) & article_types:
            yield obj


def _without_organizations(value, id_index: dict) -> list:
    """Drop JSON-LD ``author`` entries typed as an organization (usually the publisher)."""
    kept = []
    for item in value if isinstance(value, list) else [value]:
        node = item
        if isinstance(item, dict) and not item.get("@type"):
            ref = item.get("@id")
            node = id_index.get(ref, item) if isinstance(ref, str) else item
        types = _as_types(node.get("@type")) if isinstance(node, dict) else set()
        if not any(t.endswith("Organization") or t == "Corporation" for t in types):
            kept.append(item)
    return kept


def extract_article_authors(html: str | None, url: str = "", *, structured_only: bool = False) -> list[str]:
    """Extract all deterministic portal byline authors from raw HTML.

    ``structured_only`` (unattended writes) skips organization authors and the
    ``<meta>`` fallback, which usually names the publisher.
    """
    if not html:
        return []
    if _is_onet_url(url):
        return _extract_onet_authors(html)
    author = extract_article_author(html, url)
    if author:
        return [author]
    id_index = _jsonld_id_index(html)
    for article in _article_jsonld_objects(html):
        value = article.get("author")
        if structured_only:
            value = _without_organizations(value, id_index)
        names = _author_names(value, id_index)
        if names:
            return names
    if structured_only:
        return []
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.select_one('meta[name="author"], meta[property="article:author"]')
    value = (meta.get("content") or "").strip() if meta else ""
    return [value] if value else []


def _local_date(value: str) -> str | None:
    """ISO date of a metadata value, in Polish time when it carries an offset."""
    try:
        parsed = dt.datetime.fromisoformat(value.strip())
    except ValueError:
        match = re.search(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", value)
        return match.group(1) if match else None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_LOCAL_TIMEZONE)
    return parsed.date().isoformat()


def extract_article_publication_date(html: str | None, url: str = "", *, structured_only: bool = False) -> str | None:
    """Return an ISO publication date from structured HTML metadata.

    ``structured_only`` (unattended writes) ignores bare ``<time>`` elements,
    which may date a related article or a comment.
    """
    if not html:
        return None
    candidates: list[str] = []
    for article in _article_jsonld_objects(html):
        value = article.get("datePublished")
        if isinstance(value, str):
            candidates.append(value)
    soup = BeautifulSoup(html, "html.parser")
    selectors = ['meta[property="article:published_time"]', 'meta[name="date"]', 'meta[name="pubdate"]']
    if not structured_only:
        selectors.append("time[datetime]")
    for selector in selectors:
        node = soup.select_one(selector)
        if node:
            value = node.get("content") or node.get("datetime")
            if value:
                candidates.append(value)
    for value in candidates:
        date = _local_date(value)
        if date:
            return date
    return None


def extract_article_author(html: str | None, url: str = "") -> str | None:
    """Extract a content author's name from raw HTML.

    WP's standard ``<meta name="author">`` identifies the publisher (usually
    Grupa Wirtualna Polska), not the article byline, so it is intentionally
    ignored.  ``cauthor`` and the visible WP byline are portal-specific and
    refer to the actual content author.
    """
    if not html or not _is_wp_url(url):
        return None

    # WP analytics payload. Parsing the quoted JSON value also handles escaped
    # Unicode without maintaining a second HTML/JS unescape implementation.
    match = re.search(r'"cauthor"\s*:\s*("(?:\\.|[^"\\])*")', html)
    if match:
        try:
            author = json.loads(match.group(1)).strip()
        except (json.JSONDecodeError, AttributeError):
            author = ""
        if author:
            return _strip_author_label_prefix(author)

    soup = BeautifulSoup(html, "html.parser")
    byline = soup.select_one("#wp-article-author-info .wp-article-author-link, .wp-article-author-link")
    if byline:
        author = byline.get_text(" ", strip=True)
        if author:
            return _strip_author_label_prefix(author)

    return None
