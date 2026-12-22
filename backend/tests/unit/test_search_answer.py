import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import flask
import pytest

from library import search_answer, search_routes

FIXTURES = Path(__file__).parents[1] / 'fixtures'


@pytest.fixture
def template_session(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    session.scalar.return_value = None
    monkeypatch.setattr(search_answer.prompt_templates, "get_session", lambda: session)
    return session


@pytest.fixture
def answer_api(monkeypatch, template_session):
    app = flask.Flask(__name__)
    app.register_blueprint(search_routes.bp)
    docs = [
        SimpleNamespace(id=11345, title="WP", is_private=False,
                        text="WP wymienia Wielką Brytanię wśród uczestników Legolandu.", text_md=None, text_raw=None),
        SimpleNamespace(id=11346, title="Onet", is_private=False, text=None, text_md=None,
                        text_raw="Onet podaje, że udział Wielkiej Brytanii w Legolandzie pozostaje niepotwierdzony."),
        SimpleNamespace(id=90, title="Notatka", is_private=True, text="Poufna notatka", text_md=None, text_raw=None),
    ]
    monkeypatch.setattr(search_routes, "get_scoped_session", lambda: SimpleNamespace(execute=lambda _: docs))
    monkeypatch.setattr(search_answer, "is_selectable", lambda model, task: model == "openrouter/test")
    monkeypatch.setattr(search_answer, "get_models", lambda: [
        SimpleNamespace(model_id="openrouter/test", external=True, provider="openrouter"),
    ])
    monkeypatch.setattr(search_answer, "supports_structured_output", lambda model: True)
    return app.test_client()


@pytest.mark.parametrize("structured", [False, True])
def test_answer_keeps_both_legoland_sources_and_does_not_send_private_document(answer_api, monkeypatch, structured):
    monkeypatch.setattr(search_answer, "supports_structured_output", lambda model: structured)

    def generate(prompt, **kwargs):
        data = json.loads(prompt)
        assert data["question"] == "Co wiemy o operacji Legoland?"
        assert [source["id"] for source in data["sources"]] == [1, 2]
        assert "niepotwierdzony" in data["sources"][0]["text"]
        assert "wśród uczestników" in data["sources"][1]["text"]
        assert kwargs["model"] == "openrouter/test"
        assert kwargs["store_payload"] is False
        assert kwargs["prompt_version"] == "search_answer-builtin"
        assert prompt.encode("utf-8") == (FIXTURES / "search_answer_user_prompt.txt").read_bytes()
        assert kwargs["system_prompt"].encode("utf-8") == (FIXTURES / "search_answer_system_prompt.txt").read_bytes()
        if structured:
            assert kwargs["response_format"]["type"] == "json_schema"
            paragraph_schema = kwargs["response_format"]["json_schema"]["schema"]["properties"]["paragraphs"]
            assert paragraph_schema["maxItems"] == 5
            assert paragraph_schema["items"]["properties"]["text"]["maxLength"] == 450
        else:
            assert kwargs["response_format"] is None
        return SimpleNamespace(response_text=json.dumps({"paragraphs": [
            {"text": "WP wymienia Wielką Brytanię wśród uczestników.", "source_ids": [2]},
            {"text": "Według Onetu udział jest niepotwierdzony.", "source_ids": [1]},
        ]}))

    monkeypatch.setattr(search_answer, "ai_ask", generate)
    response = answer_api.post("/search/answer", json={
        "question": "Co wiemy o operacji Legoland?", "document_ids": [11346, 11345, 90], "model": "openrouter/test",
    })
    assert response.status_code == 200
    data = response.get_json()
    assert [paragraph["source_ids"] for paragraph in data["paragraphs"]] == [[11345], [11346]]
    assert data["skipped_source_ids"] == [90]


def test_answer_rejects_citation_outside_selected_sources(answer_api, monkeypatch):
    monkeypatch.setattr(search_answer, "ai_ask", lambda *args, **kwargs: SimpleNamespace(
        response_text='{"paragraphs":[{"text":"Odpowiedź","source_ids":[2]}]}',
    ))
    response = answer_api.post("/search/answer", json={
        "question": "Co wiemy o operacji Legoland?", "document_ids": [11345], "model": "openrouter/test",
    })
    assert response.status_code == 502


def test_excerpt_includes_relevant_passage_after_the_first_6000_characters():
    body = ("Wcześniejszy paragraf o innym temacie. " * 400) + "\n\nLegoland to kryptonim."
    excerpt = search_answer._excerpt(body, "Co wiemy o operacji Legoland?")
    assert len(excerpt) <= search_answer.MAX_SOURCE_CHARS
    assert "Legoland to kryptonim." in excerpt


@pytest.mark.parametrize("broken", [False, True])
def test_answer_resolves_the_active_template_or_falls_back(answer_api, template_session, monkeypatch, broken):
    template_session.scalar.return_value = SimpleNamespace(
        id=1, variant="search_answer", version=3, system_template="Instrukcje.",
        user_template="{{ unknown }}" if broken else "Materiał: {{ material }}",
    )
    ask = MagicMock(return_value=SimpleNamespace(response_text='{"paragraphs":[]}'))
    monkeypatch.setattr(search_answer, "ai_ask", ask)

    response = answer_api.post("/search/answer", json={
        "question": "Co wiemy?", "document_ids": [11345], "model": "openrouter/test",
    })

    assert response.status_code == 200
    assert ask.call_args.kwargs["store_payload"] is False
    if broken:
        assert ask.call_args.kwargs["prompt_version"] == "search_answer-builtin"
        assert ask.call_args.kwargs["system_prompt"].encode("utf-8") == (
            FIXTURES / "search_answer_system_prompt.txt"
        ).read_bytes()
    else:
        assert ask.call_args.kwargs["prompt_version"] == "search_answer-v3"
        assert ask.call_args.kwargs["system_prompt"] == "Instrukcje."
        assert json.loads(ask.call_args.args[0].removeprefix("Materiał: "))["question"] == "Co wiemy?"
