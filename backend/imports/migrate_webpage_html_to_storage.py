#!/usr/bin/env python3
"""Move webpage HTML from ``documents.text_raw`` to object storage and drop plain-text copies.

Dry-run by default; ``--apply`` uploads and clears the column.

    python imports/migrate_webpage_html_to_storage.py [--apply] [--document-id N] [--limit N]

A value is cleared only when nothing is lost:
- HTML: the stored ``{uuid}.html`` reads back byte for byte equal to the column,
- plain text: the column is identical to ``documents.text``.
A stored file that differs from the column, or plain text that differs from ``text``, is left alone.
"""

import argparse
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select  # noqa: E402

from library.db.engine import get_session  # noqa: E402
from library.db.models import Document  # noqa: E402
from library.raw_html import looks_like_html  # noqa: E402


def migrate_document(doc, storage, apply: bool) -> str:
    """Handle one webpage document and return the outcome; ``doc.text_raw`` is cleared only with ``apply``."""
    raw = doc.text_raw
    if not raw:
        return "empty"
    if not looks_like_html(raw):
        if raw != doc.text:
            return "text_differs_kept"
        if apply:
            doc.text_raw = None
        return "text_copy"
    if not doc.uuid:
        return "no_uuid_kept"

    key = f"{doc.uuid}.html"
    data = raw.encode("utf-8")
    if storage.exists(key):
        if storage.get_bytes(key) != data:
            return "html_conflict_kept"
        outcome = "html_already_stored"
    else:
        outcome = "html_upload"
        if apply:
            storage.put_bytes(key, data, "text/html; charset=utf-8")
            if storage.get_bytes(key) != data:
                return "html_verify_failed_kept"
    if apply:
        doc.text_raw = None
    return outcome


def main() -> None:
    from library.config_loader import load_config
    from library.storage import storage_from_config

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry-run)")
    parser.add_argument("--document-id", type=int)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()

    storage = storage_from_config(load_config())
    session = get_session()
    query = select(Document.id).where(
        Document.document_type == "webpage", Document.text_raw.is_not(None), Document.text_raw != ""
    ).order_by(Document.id)
    if args.document_id:
        query = query.where(Document.id == args.document_id)
    ids = session.scalars(query.limit(args.limit)).all()

    counts: Counter = Counter()
    sizes: Counter = Counter()
    for doc_id in ids:
        doc = session.get(Document, doc_id)
        size = len((doc.text_raw or "").encode("utf-8"))
        outcome = migrate_document(doc, storage, args.apply)
        counts[outcome] += 1
        sizes[outcome] += size
        if outcome.startswith(("html_conflict", "html_verify", "no_uuid")):
            print(f"{doc_id}: {outcome}")
        if args.apply:
            session.commit()
        session.expunge_all()

    print(f"{'apply' if args.apply else 'dry-run'}: sprawdzono {len(ids)}")
    for outcome in sorted(counts):
        print(f"  {outcome}: {counts[outcome]} ({sizes[outcome] / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()
