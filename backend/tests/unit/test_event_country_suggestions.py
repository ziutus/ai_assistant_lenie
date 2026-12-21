"""suggest_countries: a timeline entry gets country hints from its own text and from its document."""

from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from library import world_events_service as world
from library.geopolitics_service import GeopoliticsError


class _Session:
    def __init__(self, event, doc):
        self._objects = {"DocumentEvent": event, "Document": doc}

    def get(self, model, _id):
        return self._objects.get(model.__name__)


def _event(**kw):
    base = {"id": 1, "document_id": 7, "anchor_quote": "", "description": "", "date_text": ""}
    return SimpleNamespace(**{**base, **kw})


def test_country_named_in_entry_is_strong_hint(monkeypatch):
    monkeypatch.setattr("library.entity_text.document_ner_text", lambda doc: "")
    result = world.suggest_countries(
        _Session(_event(description="Rząd Norwegii zniszczył dzienniki."), SimpleNamespace()), 1,
    )
    assert [c["slug"] for c in result["in_entry"]] == ["norwegia"]


def test_document_countries_exclude_entry_ones_and_are_limited(monkeypatch):
    text = "Norwegia Norwegia Norwegia Szwecja Szwecja Dania " * 2
    monkeypatch.setattr("library.entity_text.document_ner_text", lambda doc: text)
    result = world.suggest_countries(
        _Session(_event(description="Zniszczono dzienniki w Oslo."), SimpleNamespace()), 1, document_limit=2,
    )
    assert result["in_entry"] == []
    assert [c["slug"] for c in result["in_document"]] == ["norwegia", "szwecja"]


def test_unknown_entry_is_404():
    with pytest.raises(GeopoliticsError):
        world.suggest_countries(_Session(None, None), 1)
