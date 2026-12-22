#!/usr/bin/env python3
"""Fill the chapter / character anchor of registry event sources (``geo_event_sources``) that have none.

A source stores a verbatim quote of a document; the anchor says WHERE in ``documents.text`` it is (chapter as
``/ner/:id`` numbers them, 0 = preamble, plus the character offset), so the registry can link to the right
chapter. Dry-run by default; a source already anchored is never changed; quotes not found are listed.

Usage:
    cd backend
    PYTHONPATH=. .venv/Scripts/python imports/backfill_geo_event_source_anchors.py            # dry-run
    PYTHONPATH=. .venv/Scripts/python imports/backfill_geo_event_source_anchors.py --apply
    PYTHONPATH=. .venv/Scripts/python imports/backfill_geo_event_source_anchors.py --event 156
"""

import argparse
import json

from library.config_loader import load_config

cfg = load_config()  # noqa: F841 — side effect: populates os.environ for library modules

from library.db.engine import get_session  # noqa: E402
from library.geo_event_source_anchor import backfill_anchors  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="Write the anchors (default: dry-run)")
    parser.add_argument("--event", type=int, help="Only the sources of one registry event")
    args = parser.parse_args()
    session = get_session()
    try:
        print(json.dumps(backfill_anchors(session, apply=args.apply, event_id=args.event), indent=2))
    finally:
        session.close()


if __name__ == "__main__":
    main()
