#!/usr/bin/env python3
"""Fill empty author / publication date of webpage documents from their stored HTML.

Dry-run by default; ``--apply`` writes. No LLM, no downloads.

    python imports/backfill_html_metadata.py [--apply] [--document-id N] [--limit N] [--verbose]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import or_, select  # noqa: E402

from library.db.engine import get_session  # noqa: E402
from library.db.models import Document  # noqa: E402
from library.html_metadata_fill import fill_metadata_from_html, plan_metadata_from_html  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry-run)")
    parser.add_argument("--document-id", type=int)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--verbose", action="store_true", help="print every planned change")
    args = parser.parse_args()

    session = get_session()
    query = select(Document.id).where(
        Document.document_type == "webpage",
        Document.text_raw.is_not(None),
        or_(Document.byline.is_(None), Document.byline == "", Document.published_on.is_(None)),
    ).order_by(Document.id)
    if args.document_id:
        query = query.where(Document.id == args.document_id)
    ids = session.scalars(query.limit(args.limit)).all()

    authors = dates = 0
    for doc_id in ids:
        doc = session.get(Document, doc_id)
        plan = fill_metadata_from_html(session, doc) if args.apply else plan_metadata_from_html(doc)
        authors += "authors" in plan
        dates += "published_on" in plan
        if plan and args.verbose:
            print(doc_id, ", ".join(plan.get("authors", [])) or "-", plan.get("published_on") or "-")
        if args.apply:
            session.commit()
        session.expunge_all()

    mode = "zapisano" if args.apply else "dry-run"
    print(f"{mode}: sprawdzono {len(ids)}, autor do uzupełnienia {authors}, data {dates}")


if __name__ == "__main__":
    main()
