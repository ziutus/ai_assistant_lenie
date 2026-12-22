import types
from unittest.mock import MagicMock

import pytest

from src import main


@pytest.fixture
def client(monkeypatch):
    fake_root = types.SimpleNamespace(pos_="PROPN", morph="Case=Nom|Gender=Masc|Number=Sing")
    fake_ent = MagicMock(
        text="Donald Tusk", label_="persName", lemma_="Donald Tusk", start_char=0, end_char=11, root=fake_root,
    )
    fake_ent.__iter__.return_value = [
        types.SimpleNamespace(text=name, morph=fake_root.morph) for name in ("Donald", "Tusk")
    ]
    fake_doc = types.SimpleNamespace(ents=[fake_ent])
    monkeypatch.setattr(main, "get_nlp", lambda: MagicMock(return_value=fake_doc))
    main.app.testing = True
    return main.app.test_client()


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "ok"}


def test_ner_returns_entities(client):
    resp = client.post("/ner", json={"text": "Donald Tusk"})
    assert resp.status_code == 200
    assert resp.get_json() == {
        "entities": [
            {
                "text": "Donald Tusk",
                "label": "persName",
                "lemma": "Donald Tusk",
                "start": 0,
                "end": 11,
                "pos": "PROPN",
                "morph": "Case=Nom|Gender=Masc|Number=Sing",
                "tokens": [
                    {"text": name, "morph": "Case=Nom|Gender=Masc|Number=Sing"}
                    for name in ("Donald", "Tusk")
                ],
            }
        ]
    }


def test_ner_requires_text(client):
    resp = client.post("/ner", json={})
    assert resp.status_code == 400


def test_ner_requires_nonempty_text(client):
    resp = client.post("/ner", json={"text": ""})
    assert resp.status_code == 400


def test_tokens_only_for_persons_and_preserve_token_morphology(client, monkeypatch):
    from spacy.tokens import Doc, Span
    from spacy.vocab import Vocab

    doc = Doc(Vocab(), words=["Putinem", "Gierasimow", "Warszawa"])
    for token, morph in zip(doc, ["Case=Ins|Gender=Masc", "Case=Nom|Gender=Masc", "Case=Nom|Gender=Fem"]):
        token.set_morph(morph)
    doc.ents = [Span(doc, 0, 2, label="persName"), Span(doc, 2, 3, label="placeName")]
    monkeypatch.setattr(main, "get_nlp", lambda: lambda text: doc)
    entities = client.post("/ner", json={"text": doc.text}).get_json()["entities"]
    assert entities[0]["tokens"] == [
        {"text": "Putinem", "morph": "Case=Ins|Gender=Masc"},
        {"text": "Gierasimow", "morph": "Case=Nom|Gender=Masc"},
    ]
    assert "tokens" not in entities[1]
