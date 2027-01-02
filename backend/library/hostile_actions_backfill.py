"""Run the hostile-action rule (no LLM, no cost) over stored documents.

    python -m library.hostile_actions_backfill                    # dry run: what the rule finds
    python -m library.hostile_actions_backfill --apply            # store events and PROPOSED assessments
    python -m library.hostile_actions_backfill --document-id 11423

Lives in ``library/`` because the backend image does not contain ``imports/``. It uses the same text and
reference date as the geopolitics detection, so running it again only adds missing sources.
"""

import argparse
import os
import sys

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from library.db.engine import get_session
from library.db.models import Document
from library.geopolitics_detect import _reference_date, analysis_input, detection_summary
from library.geopolitics_hostile_actions import propose_from_hostile_actions
from library.hostile_action_mentions import HYPOTHETICAL, NEGATED, detect_hostile_actions


def _proposable(found) -> bool:
    return found.status not in (NEGATED, HYPOTHETICAL) and bool(found.actors) and bool(found.targets)


def run(session: Session, *, apply: bool, document_ids: list[int] | None = None, progress=print) -> dict:
    query = select(Document.id).where(or_(Document.text.is_not(None), Document.text_md.is_not(None)))
    if document_ids:
        query = query.where(Document.id.in_(document_ids))
    ids = sorted(session.scalars(query).all())
    report = {"documents": len(ids), "with_actions": 0, "events_created": 0, "assessments_proposed": 0,
              "failed": []}
    for document_id in ids:
        try:
            doc = session.get(Document, document_id)
            # Cheap pre-check on the stored text; most documents name no hostile action at all.
            if not detect_hostile_actions(f"{doc.text or ''}\n\n{doc.text_md or ''}"):
                session.expunge_all()
                continue
            text, _ = analysis_input(session, doc)
            found = [item for item in detect_hostile_actions(text) if _proposable(item)]
            if found:
                report["with_actions"] += 1
                for item in found:
                    progress(f"{document_id}: {item.label}: {', '.join(item.actors)} → {', '.join(item.targets)}")
                if apply:
                    summary = detection_summary(document_id, "rule", "rule")
                    propose_from_hostile_actions(session, document_id, text, reference=_reference_date(doc),
                                                 user_id=None, summary=summary)
                    session.commit()
                    report["events_created"] += summary["events_created"]
                    report["assessments_proposed"] += summary["assessments_proposed"]
        except Exception as exc:  # one bad document must not stop the run
            session.rollback()
            report["failed"].append(document_id)
            progress(f"{document_id}: {type(exc).__name__}: {exc}")
        session.expunge_all()
    session.rollback()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--apply", action="store_true", help="write events and proposals (default: dry run)")
    parser.add_argument("--document-id", type=int, action="append", help="only these documents (repeatable)")
    args = parser.parse_args(argv)
    if not args.apply:
        os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"
    session = get_session()
    try:
        report = run(session, apply=args.apply, document_ids=args.document_id)
    finally:
        session.close()
    print(f"\ndocuments: {report['documents']}, with a hostile action and a named target: {report['with_actions']}, "
          f"events created: {report['events_created']}, assessments proposed: {report['assessments_proposed']}, "
          f"failed: {len(report['failed'])}")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
