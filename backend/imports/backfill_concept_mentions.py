"""Backfill registry concepts only. Dry-run by default; --apply commits each document. No NER or LLM calls."""

import argparse
import json

from sqlalchemy import select

from library.concept_detection import apply_concept_mentions, plan_concept_mentions
from library.db.engine import get_session
from library.db.models import Document
from library.entity_text import document_ner_text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--document-id", type=int)
    args = parser.parse_args(argv)
    session = get_session()
    try:
        query = select(Document.id).order_by(Document.id)
        if args.document_id is not None:
            query = query.where(Document.id == args.document_id)
        for document_id in session.scalars(query).all():
            doc = session.get(Document, document_id)
            text = document_ner_text(doc)
            plan = plan_concept_mentions(session, document_id, text)
            for match in plan:
                print(json.dumps({
                    "document_id": doc.id, "title": doc.title, "concept": match.concept.name,
                    "count": match.mention_count, "surfaces": match.surfaces,
                    "status": match.skip_reason or ("apply" if args.apply else "would add"),
                }, ensure_ascii=False))
            if args.apply:
                apply_concept_mentions(session, document_id, text)
                session.commit()
            else:
                session.rollback()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    main()
