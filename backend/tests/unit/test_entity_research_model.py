"""Entity research model selection; every setting/model lookup is mocked."""

from unittest.mock import MagicMock, patch

import pytest

from library import entity_research_model as choice

HEADERS = {"x-api-key": "test-api-key"}


@pytest.fixture
def client():
    import server

    server.app.config["TESTING"] = True
    with patch.object(server, "check_auth_header"):
        with server.app.test_client() as client:
            yield client


@pytest.mark.parametrize("saved,allowed,expected", [
    ("saved", ["saved", "tagging"], "saved"),
    (None, ["tagging"], "tagging"),
    ("retired", ["tagging"], "tagging"),
    (42, ["first"], "first"),
    ("unavailable", ["first"], "first"),
    (None, [], None),
])
def test_default_fallback(saved, allowed, expected):
    with patch("library.app_settings.get_setting", return_value=saved), patch(
        "library.article_tagging._tagging_model", return_value="tagging",
    ), patch("library.llm_model_registry.is_selectable", side_effect=lambda model, task: model in allowed), patch(
        "library.llm_model_registry.selectable_models",
        return_value=[{"id": "unavailable", "available": False}]
        + [{"id": model, "available": True} for model in allowed],
    ):
        assert choice.default_model(MagicMock()) == expected


def test_get_model_response(client):
    models = [{"id": "chosen", "available": True, "context_length": 32000}]
    with patch("server.get_scoped_session"), patch("library.app_settings.get_setting", return_value="chosen"), patch(
        "library.llm_model_registry.is_selectable", return_value=True,
    ), patch("library.llm_model_registry.selectable_models", return_value=models) as listing:
        response = client.get("/entity_research/model", headers=HEADERS)
    assert response.status_code == 200
    assert response.json == {"status": "success", "default_model": "chosen", "saved": True, "models": models}
    listing.assert_called_once_with("entity_research")


@pytest.mark.parametrize("model", ["chosen", None])
def test_put_model_and_reset(client, model):
    session = MagicMock()
    with patch("server.get_scoped_session", return_value=session), patch(
        "library.llm_model_registry.is_selectable", return_value=True,
    ), patch("library.app_settings.set_setting") as save, patch.object(choice, "default_model", return_value="effective"):
        response = client.put("/entity_research/model", headers=HEADERS, json={"model": model})
    assert response.status_code == 200
    assert response.json == {"status": "success", "default_model": "effective", "saved": model is not None}
    save.assert_called_once_with(session, "entity_research_model", model)


@pytest.mark.parametrize("body", [{}, {"model": 7}, {"model": "bad"}, {"model": ""}, {"model": []}])
def test_put_rejects_bad_model(client, body):
    with patch("library.llm_model_registry.is_selectable", return_value=False), patch(
        "library.app_settings.set_setting",
    ) as save:
        assert client.put("/entity_research/model", headers=HEADERS, json=body).status_code == 400
    save.assert_not_called()


@pytest.mark.parametrize("method", ["get", "put"])
def test_model_requires_api_key(client, method):
    from flask import abort

    with patch("server.check_auth_header", side_effect=lambda: abort(401)) as auth:
        assert getattr(client, method)("/entity_research/model").status_code == 401
    auth.assert_called_once()


@pytest.mark.parametrize("model", [None, 42, False, [], {}, "", "bad"])
def test_post_rejects_explicit_invalid_model_before_database(client, model):
    with patch("library.llm_model_registry.is_selectable", return_value=False), patch(
        "server.get_scoped_session",
    ) as session:
        response = client.post("/website_entities/1/research_description", headers=HEADERS, json={"model": model})
    assert response.status_code == 400
    session.return_value.get.assert_not_called()
    session.return_value.execute.assert_not_called()


@pytest.mark.parametrize("explicit", [True, False])
def test_same_model_reaches_both_llm_calls(client, explicit):
    from library.db.models import AppSetting, DocumentEntity

    session = MagicMock()
    entity = DocumentEntity(id=1, document_id=2, entity_type="persName", entity_text="Czajkowskiego")
    session.get.side_effect = lambda model, _key, **_kwargs: {
        DocumentEntity: entity, AppSetting: AppSetting(value="test-only-key")
    }.get(model)
    body = {"kind": "person", "mention": "Czajkowskiego", "source": "Piotr Czajkowski."}
    if explicit:
        body["model"] = "override"
    with patch("server.get_scoped_session", return_value=session), patch.object(
        choice, "default_model", return_value="household",
    ) as default, patch("library.llm_model_registry.is_selectable", return_value=True), patch(
        "library.entity_research.linked_person_id", return_value=None,
    ), patch("library.ai.ai_ask", side_effect=[
        MagicMock(response_text="Piotr Czajkowski"), MagicMock(response_text="Kompozytor."),
    ]) as ask:
        response = client.post("/website_entities/1/research_description", headers=HEADERS, json=body)
    assert response.status_code == 200
    assert [call.kwargs["model"] for call in ask.call_args_list] == ["override" if explicit else "household"] * 2
    assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [
        "entity_research_name-builtin", "entity_research_description-builtin"
    ]
    assert all("store_payload" not in call.kwargs for call in ask.call_args_list)
    assert set(response.json["proposal_tokens"]) == {"canonical_name", "long_description"}
    assert default.call_count == (0 if explicit else 1)
    session.commit.assert_not_called()


def test_entity_research_is_a_plain_text_registry_task(monkeypatch):
    from library import llm_model_registry as registry
    from library import llm_model_store as store

    monkeypatch.setattr(store, "get_models", lambda: [store.ModelEntry("plain", "Plain", "openai")])
    monkeypatch.setattr(registry, "_provider_problem", lambda provider: None)
    assert registry.is_selectable("plain", "entity_research")
