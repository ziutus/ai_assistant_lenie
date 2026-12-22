"""HTTP contract of /llm_models (ADR-032) with the session replaced by a mock."""

import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

import flask
from sqlalchemy.exc import IntegrityError

from library import llm_model_routes as routes
from library.db.models import LlmModel


@pytest.fixture
def api(monkeypatch):
    app = flask.Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(routes.bp)

    @app.before_request
    def auth():
        flask.g.auth = SimpleNamespace(kind=flask.request.headers.get("X-Kind", "service"))

    session = MagicMock()
    session.get.return_value = None
    session.scalars.return_value.first.return_value = None
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    invalidate = MagicMock()
    monkeypatch.setattr(routes, "invalidate_cache", invalidate)
    return app.test_client(), session, invalidate


def vertex(**overrides):
    return {"model_id": "gemini-4-flash", "label": "Gemini 4 Flash", "provider": "google-vertexai", **overrides}


def stored(**overrides):
    fields = dict(id=7, model_id="gemini-4-flash", label="Gemini 4 Flash", provider="google-vertexai", external=False,
                  verified=False, status="active", retires_on=None, note=None,
                  created_at=datetime.datetime(2026, 10, 29), updated_at=datetime.datetime(2026, 10, 29))
    return LlmModel(**{**fields, **overrides})


class TestList:
    def test_lists_models_with_iso_dates(self, api):
        client, session, _ = api
        session.scalars.return_value.all.return_value = [stored(retires_on=datetime.date(2027, 1, 2))]
        body = client.get("/llm_models", headers={"X-Kind": "user"}).get_json()
        assert body["models"][0]["model_id"] == "gemini-4-flash" and body["models"][0]["retires_on"] == "2027-01-02"

    def test_unknown_status_filter_is_a_400(self, api):
        assert api[0].get("/llm_models?status=gone").status_code == 400


class TestAdd:
    def test_creates_and_busts_the_cache_with_a_pricing_warning(self, api):
        client, session, invalidate = api
        response = client.post("/llm_models", json=vertex())
        assert response.status_code == 201
        session.add.assert_called_once()
        invalidate.assert_called_once()
        assert "llm_pricing" in response.get_json()["warnings"][0]

    def test_records_when_the_model_was_added(self, api):
        client, session, _ = api
        client.post("/llm_models", json=vertex())
        added = session.add.call_args.args[0]
        assert (added.added_on, added.retired_on) == (datetime.date.today(), None)

    def test_creates_a_model_with_its_token_limits(self, api):
        client, session, _ = api
        response = client.post("/llm_models", json=vertex(context_length=1048576, max_output_tokens=65536))
        assert response.status_code == 201
        added = session.add.call_args.args[0]
        assert (added.context_length, added.max_output_tokens) == (1048576, 65536)

    def test_openrouter_model_needs_no_pricing_row(self, api):
        client, _, _ = api
        response = client.post("/llm_models", json=vertex(model_id="openrouter/google/gemma-3-27b-it", provider="openrouter"))
        assert response.status_code == 201 and response.get_json()["warnings"] == []

    def test_needs_a_service_key(self, api):
        client, session, _ = api
        assert client.post("/llm_models", json=vertex(), headers={"X-Kind": "user"}).status_code == 403
        session.add.assert_not_called()

    def test_invalid_row_is_a_400(self, api):
        assert api[0].post("/llm_models", json=vertex(provider="bedrock")).status_code == 400

    def test_duplicate_model_id_is_a_409(self, api):
        client, session, invalidate = api
        session.scalars.return_value.first.return_value = 3
        assert client.post("/llm_models", json=vertex()).status_code == 409
        invalidate.assert_not_called()

    def test_race_on_the_unique_index_is_a_409(self, api):
        client, session, _ = api
        session.commit.side_effect = IntegrityError("x", {}, Exception())
        assert client.post("/llm_models", json=vertex()).status_code == 409
        session.rollback.assert_called_once()

    def test_body_must_be_an_object(self, api):
        assert api[0].post("/llm_models", data="[]", content_type="application/json").status_code == 400


class TestSuspend:
    def test_suspending_needs_a_reason(self, api):
        client, session, _ = api
        session.get.return_value = stored()
        response = client.patch("/llm_models/7", json={"status": "suspended"})
        assert response.status_code == 400 and "powodu" in response.get_json()["message"]

    def test_suspend_and_resume_keep_retired_history_clean(self, api):
        client, session, _ = api
        model = stored()
        session.get.return_value = model
        client.patch("/llm_models/7", json={"status": "suspended", "suspended_reason": "Puste odpowiedzi"})
        assert (model.status, model.suspended_reason) == ("suspended", "Puste odpowiedzi")
        assert model.suspended_at == datetime.date.today() and model.retired_on is None
        client.patch("/llm_models/7", json={"status": "active"})
        assert (model.status, model.suspended_reason, model.suspended_at) == ("active", None, None)


class TestPatch:
    def test_retiring_a_model_is_one_patch(self, api):
        client, session, invalidate = api
        model = stored(model_id="openrouter/google/gemini-2.5-flash-lite", provider="openrouter", status="deprecated")
        session.get.return_value = model
        response = client.patch("/llm_models/7", json={"status": "retired", "note": "Przestał działać"})
        assert response.status_code == 200 and model.status == "retired" and model.note == "Przestał działać"
        invalidate.assert_called_once()

    def test_retiring_records_the_date_and_reactivating_clears_it(self, api):
        client, session, _ = api
        model = stored()
        session.get.return_value = model
        client.patch("/llm_models/7", json={"status": "retired"})
        assert model.retired_on == datetime.date.today()
        model.retired_on = datetime.date(2026, 1, 1)
        client.patch("/llm_models/7", json={"note": "x"})  # already retired: the date stays
        assert model.retired_on == datetime.date(2026, 1, 1)
        client.patch("/llm_models/7", json={"status": "active"})
        assert model.retired_on is None

    def test_unknown_model_is_a_404(self, api):
        assert api[0].patch("/llm_models/99", json={"status": "retired"}).status_code == 404

    def test_token_limits_are_set_and_cleared_without_a_deploy(self, api):
        client, session, invalidate = api
        model = stored()
        session.get.return_value = model
        response = client.patch("/llm_models/7", json={"context_length": 32768, "max_output_tokens": 4096})
        assert response.status_code == 200 and (model.context_length, model.max_output_tokens) == (32768, 4096)
        assert response.get_json()["model"]["context_length"] == 32768
        client.patch("/llm_models/7", json={"max_output_tokens": None})
        assert (model.context_length, model.max_output_tokens) == (32768, None)
        assert invalidate.call_count == 2

    def test_invalid_token_limit_is_a_400_and_changes_nothing(self, api):
        client, session, invalidate = api
        model = stored(context_length=1000)
        session.get.return_value = model
        assert client.patch("/llm_models/7", json={"context_length": -5}).status_code == 400
        assert model.context_length == 1000
        invalidate.assert_not_called()

    def test_identity_fields_are_immutable(self, api):
        client, session, _ = api
        session.get.return_value = stored()
        assert client.patch("/llm_models/7", json={"provider": "openai"}).status_code == 400
        assert client.patch("/llm_models/7", json={"model_id": "other"}).status_code == 400

    def test_invalid_status_is_a_400_and_changes_nothing(self, api):
        client, session, invalidate = api
        model = stored()
        session.get.return_value = model
        assert client.patch("/llm_models/7", json={"status": "gone"}).status_code == 400
        assert model.status == "active"
        invalidate.assert_not_called()

    def test_needs_a_service_key(self, api):
        assert api[0].patch("/llm_models/7", json={"status": "retired"}, headers={"X-Kind": "user"}).status_code == 403


class TestDelete:
    def test_deletes_and_busts_the_cache(self, api):
        client, session, invalidate = api
        session.get.return_value = stored()
        assert client.delete("/llm_models/7").status_code == 200
        session.delete.assert_called_once()
        invalidate.assert_called_once()

    def test_unknown_model_is_a_404(self, api):
        assert api[0].delete("/llm_models/99").status_code == 404


class TestCatalog:
    def test_alerts_are_readable_by_user(self, api, monkeypatch):
        from library import llm_catalog_monitor
        monkeypatch.setattr(llm_catalog_monitor, "alerts", lambda session: [{"kind": "missing"}])
        response = api[0].get("/llm_models/alerts", headers={"X-Kind": "user"})
        assert response.status_code == 200
        assert response.get_json()["alerts"] == [{"kind": "missing"}]

    def test_check_runs_now(self, api, monkeypatch):
        from library import llm_catalog_monitor
        check = MagicMock(return_value={"cloudferro": {"models": 2}})
        monkeypatch.setattr(llm_catalog_monitor, "check_catalogs", check)
        monkeypatch.setattr(llm_catalog_monitor, "alerts", lambda session: [])
        assert api[0].post("/llm_models/catalog/check").status_code == 200
        check.assert_called_once_with(api[1])

    def test_household_key_may_acknowledge_a_new_model(self, api):
        from library.db.models import LlmCatalogModel
        client, session, _ = api
        session.get.return_value = LlmCatalogModel(id=7)
        assert client.post("/llm_models/alerts/7/ack", headers={"X-Kind": "user"}).status_code == 200
        session.commit.assert_called_once()

    def test_ack_and_missing_id(self, api):
        from library.db.models import LlmCatalogModel
        client, session, _ = api
        assert client.post("/llm_models/alerts/7/ack").status_code == 404
        row = LlmCatalogModel(id=7)
        session.get.return_value = row
        assert client.post("/llm_models/alerts/7/ack").status_code == 200
        assert row.acknowledged_at is not None
        session.commit.assert_called_once()

    def test_ack_rolls_back(self, api):
        from library.db.models import LlmCatalogModel
        api[1].get.return_value = LlmCatalogModel(id=7)
        api[1].commit.side_effect = RuntimeError("write failed")
        with pytest.raises(RuntimeError):
            api[0].post("/llm_models/alerts/7/ack")
        api[1].rollback.assert_called_once()
