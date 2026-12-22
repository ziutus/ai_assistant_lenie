"""Marking a wrongly analysed timeline entry and writing the approved fix (library/document_event_review.py)."""

import datetime
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library import document_event_review as review  # noqa: E402
from library.db.models import DocumentEvent  # noqa: E402
from library.geopolitics_service import GeopoliticsError  # noqa: E402


def _entry():
    return DocumentEvent(
        id=7, date_text="2014 roku", description="opis", date_precision="year", sort_year=2014,
        prompt_version="timeline_event_extraction-v3",
        event_date=datetime.date(2014, 1, 1), event_date_end=datetime.date(2014, 12, 31),
    )


def _session(row):
    session = MagicMock()
    session.get.return_value = row
    return session


def test_mark_and_unmark_with_a_comment():
    row = _entry()

    review.request_review(_session(row), 7, True, "  trwa do 2026  ")
    assert row.review_requested_at is not None and row.review_comment == "trwa do 2026"

    review.request_review(_session(row), 7, False, None)
    assert row.review_requested_at is None and row.review_comment is None


def test_resolving_a_request_without_changing_produced_values_keeps_provenance():
    row = _entry()
    review.apply_fix(_session(row), 7, {"description": row.description, "resolved": True})
    assert row.prompt_version == "timeline_event_extraction-v3"


def test_fix_extends_the_range_and_closes_the_request():
    row = _entry()
    row.review_requested_at = datetime.datetime(2026, 12, 19)

    review.apply_fix(_session(row), 7, {"date_text": "od 2014 roku", "event_date_end": "2026-12-16", "resolved": True})

    assert row.prompt_version is None
    assert row.event_date_end == datetime.date(2026, 12, 16)
    assert row.date_text == "od 2014 roku" and row.review_requested_at is None


@pytest.mark.parametrize("data", [
    {"event_date_end": "2013-01-01"}, {"event_date": "kiedyś"}, {"description": " "}, {"date_precision": "week"},
])
def test_fix_rejects_bad_values(data):
    with pytest.raises(GeopoliticsError):
        review.apply_fix(_session(_entry()), 7, data)


def test_unknown_entry_is_a_404():
    with pytest.raises(GeopoliticsError) as error:
        review.request_review(_session(None), 1, True, None)
    assert error.value.status == 404


def test_context_is_the_quote_with_its_surroundings():
    body = "Przed cytatem.  Rosja nie zdobyła\nterytorium. Po cytacie."

    assert review.quote_context(body, "Rosja nie zdobyła terytorium.") == (
        "Przed cytatem. Rosja nie zdobyła terytorium. Po cytacie."
    )
    assert review.quote_context(body, "czego tu nie ma") == ""
