"""The source HTML of a webpage document.

It lives in object storage as ``{uuid}.html``. ``documents.text_raw`` still holds it for documents saved
before that was the only copy, so reads try the column first and then storage. Nothing new writes HTML
into the database; ``text_raw`` keeps its other uses (transcripts, e-mails, plain captures).
"""

import logging
import re

logger = logging.getLogger(__name__)

_HTML_TAG = re.compile(r"<(?:!doctype\s+html|/?(?:html|head|body|div|article|meta|script|p|span))\b", re.IGNORECASE)


def looks_like_html(value) -> bool:
    return isinstance(value, str) and bool(_HTML_TAG.search(value))


def _storage_key(doc) -> str | None:
    uid = getattr(doc, "uuid", None)
    if getattr(doc, "document_type", None) != "webpage" or not uid:
        return None
    return f"{uid}.html"


def _default_storage():
    from library.config_loader import load_config
    from library.storage import storage_from_config

    return storage_from_config(load_config())


def source_html(doc, storage=None) -> str | None:
    """The HTML, or None when there is none or storage cannot be read (logged, never raised)."""
    stored = getattr(doc, "text_raw", None)
    if looks_like_html(stored):
        return stored
    key = _storage_key(doc)
    if key is None:
        return None
    try:
        storage = storage or _default_storage()
        if not storage.exists(key):
            return None
        return storage.get_bytes(key).decode("utf-8", errors="replace")
    except (Exception, SystemExit):
        logger.warning("Cannot read source HTML %s", key, exc_info=True)
        return None


def has_source_html(doc, storage=None) -> bool:
    """Like ``source_html`` without downloading the file. Unreadable storage counts as present,
    so a temporary outage never makes a client overwrite an existing source."""
    if looks_like_html(getattr(doc, "text_raw", None)):
        return True
    key = _storage_key(doc)
    if key is None:
        return False
    try:
        return (storage or _default_storage()).exists(key)
    except (Exception, SystemExit):
        logger.warning("Cannot check source HTML %s", key, exc_info=True)
        return True
