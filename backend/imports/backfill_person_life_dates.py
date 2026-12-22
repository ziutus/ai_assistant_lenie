#!/usr/bin/env python3
"""Fill ``persons.birth_date`` / ``death_date`` from the Wikidata entity of ``persons.wikidata_qid``.

Only empty fields are written, so hand-entered dates are never overwritten. Persons missing either date are
asked about, so a later run also picks up newly recorded deaths. Wikidata gets 50 ids per request and the script
pauses between batches; run it in portions (``--limit`` / ``--after-id``) rather than all at once.

Usage:
    cd backend
    .venv/Scripts/python imports/backfill_person_life_dates.py                # dry-run (default)
    .venv/Scripts/python imports/backfill_person_life_dates.py --apply --limit 200
"""

import argparse
import logging
import time

from library.config_loader import load_config

cfg = load_config()  # noqa: F841 — side effect: populates os.environ for library modules

from sqlalchemy import or_, select  # noqa: E402

from library.db.engine import get_session  # noqa: E402
from library.db.models import Person  # noqa: E402
from library.person_life_dates import fill_life_dates  # noqa: E402
from library.wikidata_life_dates import life_dates_for_qids  # noqa: E402

BATCH = 50
PAUSE_S = 1.0


def backfill(session, *, apply: bool, limit: int | None, after_id: int = 0) -> tuple[int, int]:
    """Returns (persons checked, persons that got a date)."""
    query = select(Person).where(
        Person.wikidata_qid.is_not(None), Person.id > after_id,
        or_(Person.birth_date.is_(None), Person.death_date.is_(None)),
    ).order_by(Person.id)
    if limit:
        query = query.limit(limit)
    persons = list(session.execute(query).scalars())
    last_id = persons[-1].id if persons else after_id
    found = 0
    for start in range(0, len(persons), BATCH):
        batch = persons[start:start + BATCH]
        dates = life_dates_for_qids([p.wikidata_qid for p in batch])
        for person in batch:
            if not fill_life_dates(person, dates.get(person.wikidata_qid, {})):
                continue
            found += 1
            # Ids only: the dates themselves stay out of the console (CodeQL clear-text logging of personal data).
            print(f"#{person.id} {person.canonical_name} ({person.wikidata_qid})")
        if apply:
            session.commit()
        time.sleep(PAUSE_S)
    if not apply:
        session.rollback()
    print(f"Ostatnie sprawdzone id: {last_id}")
    return len(persons), found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the dates (default: dry-run)")
    parser.add_argument("--limit", type=int, default=None, help="check at most N persons")
    parser.add_argument("--after-id", type=int, default=0, help="start after this person id")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    session = get_session()
    try:
        checked, found = backfill(session, apply=args.apply, limit=args.limit, after_id=args.after_id)
    finally:
        session.close()
    mode = "zapisano" if args.apply else "dry-run, nic nie zapisano"
    print(f"Sprawdzono osób: {checked}, uzupełniono daty: {found} ({mode})")


if __name__ == "__main__":
    main()
