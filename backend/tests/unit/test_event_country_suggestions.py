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


# --- LLM proposal of the registry form (event_participants_suggest) ---

from library import event_participants_suggest as sug  # noqa: E402

_KINDS = (SimpleNamespace(code="other", label="inne"), SimpleNamespace(code="crime", label="przestępstwo"))
_COUNTRIES = [{"slug": "wielka-brytania", "name": "Wielka Brytania"}, {"slug": "arabia-saudyjska", "name": "Arabia Saudyjska"}]


def test_validate_keeps_only_listed_countries_roles_and_kinds():
    data = {
        "title": " Zarzuty wobec saudyjskich dyplomatów ", "kind": "crime", "no_entities": True,
        "participants": [
            {"country": "wielka-brytania", "role": "location"},
            {"country": "arabia-saudyjska", "role": "actor"},
            {"country": "arabia-saudyjska", "role": "actor"},      # duplicate
            {"country": "norwegia", "role": "location"},           # not a candidate
            {"country": "wielka-brytania", "role": "boss"},        # unknown role
            "garbage",
        ],
    }
    proposal, rejected = sug.validate(data, _COUNTRIES, _KINDS)
    assert [(p["ref"], p["role"]) for p in proposal["participants"]] == [
        ("wielka-brytania", "location"), ("arabia-saudyjska", "actor"),
    ]
    assert proposal["kind"] == "crime" and proposal["title"] == "Zarzuty wobec saudyjskich dyplomatów"
    assert proposal["no_entities"] is False  # participants win over the flag
    assert rejected == {"invalid_json": 0, "unknown_country": 1, "unknown_role": 1, "duplicate": 1, "unknown_kind": 0}


def test_validate_unknown_kind_and_unusable_answer():
    proposal, rejected = sug.validate({"kind": "war", "participants": [], "no_entities": True}, _COUNTRIES, _KINDS)
    assert proposal["kind"] is None and proposal["no_entities"] is True and rejected["unknown_kind"] == 1
    assert sug.validate(None, _COUNTRIES, _KINDS)[0] is None


def test_parse_tolerates_fences_and_prose():
    assert sug._parse('Oto wynik:\n```json\n{"title": "x"}\n```') == {"title": "x"}
    assert sug._parse("brak") is None


def test_suggest_participants_calls_model_once_and_stores_nothing(monkeypatch):
    calls = []

    def fake_ai_ask(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return SimpleNamespace(
            response_text='{"title": "t", "kind": "other", "no_entities": false, '
                          '"participants": [{"country": "norwegia", "role": "location"}]}',
            usage=None,
        )

    monkeypatch.setattr(sug, "ai_ask", fake_ai_ask)
    monkeypatch.setattr(sug, "list_kinds", lambda session: _KINDS)
    monkeypatch.setattr(sug, "supports_structured_output", lambda model: True)
    monkeypatch.setattr("library.entity_text.document_ner_text", lambda doc: "")
    event = _event(description="Zniszczono dzienniki w Norwegii.", anchor_quote="Norwegii")
    result = sug.suggest_participants(_Session(event, SimpleNamespace(tags="", text="")), 1, model="m")
    assert len(calls) == 1 and calls[0][1]["operation"] == "world_event_participants"
    assert calls[0][1]["response_format"] is not None
    assert [p["ref"] for p in result["proposal"]["participants"]] == ["norwegia"]
    assert result["model"] == "m"
