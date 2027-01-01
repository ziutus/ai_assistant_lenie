"""Promoting a timeline entry: the registry form's click confirms, anything else stays a proposal."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library import world_events_service as world  # noqa: E402


def _session():
    session = MagicMock()
    session.get.return_value = SimpleNamespace(
        id=1, document_id=7, anchor_quote="cytat", description="opis", date_text="", event_date=None,
        date_precision="unknown",
    )
    return session


def _promote(monkeypatch, *, existing_status=None, **kwargs):
    decided = []

    def fake_create(_session, **fields):
        return SimpleNamespace(status=existing_status or fields["status"]), existing_status is None

    monkeypatch.setattr(world, "create_event", fake_create)
    monkeypatch.setattr(world, "set_event_status", lambda s, event, status, user: decided.append((status, user)))
    event, _created = world.promote_document_event(_session(), 1, user_id=3, **kwargs)
    return event, decided


def test_status_is_proposed_unless_a_person_confirms(monkeypatch):
    assert _promote(monkeypatch)[0].status == "proposed"
    assert _promote(monkeypatch, status="confirmed")[0].status == "confirmed"


def test_an_equal_waiting_proposal_is_confirmed_but_a_rejected_one_is_not_revived(monkeypatch):
    assert _promote(monkeypatch, existing_status="proposed", status="confirmed")[1] == [("confirmed", 3)]
    assert _promote(monkeypatch, existing_status="rejected", status="confirmed")[1] == []
    assert _promote(monkeypatch, existing_status="proposed")[1] == []
