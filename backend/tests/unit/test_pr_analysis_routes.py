import datetime
import decimal
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy.dialects import postgresql

from library import llm_model_registry as registry
from library import pr_analysis_routes as routes
from library.db.models import Document, DocumentPrAnalysis, DocumentPrSignal, LlmUsageLog
from library.llm_model_store import ModelEntry
from library.llm_usage.context import current_usage_context

URL = "/document/5/pr_analysis"
MODEL = routes.DEFAULT_MODEL
QUOTE = "To bardzo konkretny cytat z dokumentu."
OTHER_QUOTE = "Inny dosłowny fragment tego dokumentu."


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


@pytest.fixture
def setup(monkeypatch):
    doc = Document(id=5, document_type="webpage", is_private=False, text_md=f"{QUOTE} {OTHER_QUOTE}",
                   ingested_at=datetime.datetime(2026, 12, 20))
    session = Mock()
    session.get.side_effect = lambda cls, key, **kw: doc if cls is Document and key == doc.id else None
    session.scalars.return_value.all.return_value = []
    written = []

    def add(row):
        row.id = 100 + len(written)
        if isinstance(row, DocumentPrSignal):
            row.status = "proposed"
        written.append(row)

    session.add.side_effect = add
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(registry, "is_selectable", lambda model, task: model == MODEL and task == routes.TASK)

    model = Mock(return_value=SimpleNamespace(response_text='{"conflicts":[],"techniques":[]}',
                                              usage=SimpleNamespace(usage_log_id=7)))
    monkeypatch.setattr(routes.ai, "ai_ask", model)
    return doc, session, model, written


@pytest.mark.parametrize("kind,private", [("webpage", True), ("email", False)])
def test_refuses_private_and_non_public_documents(client, setup, kind, private):
    doc, session, model, written = setup
    doc.document_type, doc.is_private = kind, private

    assert client.post(URL, json={"model": MODEL}).status_code == 409
    model.assert_not_called()
    session.commit.assert_not_called()
    assert written == []


def test_invalid_model_is_rejected(client, setup):
    assert client.post(URL, json={"model": "ordinary"}).status_code == 400
    setup[2].assert_not_called()


def test_empty_analysis_is_saved_with_document_usage(client, setup):
    _, session, model, written = setup
    answer = model.return_value

    def call(prompt, chosen_model, **kwargs):
        assert current_usage_context() == (5, None, None)
        return answer

    model.side_effect = call
    response = client.post(URL, json={"model": MODEL})

    assert response.status_code == 200
    body = response.get_json()
    assert body["signals"] == []
    assert body["latest_analysis"]["reference_date"] == "2026-12-20"
    assert body["latest_analysis"]["reference_date_source"] == "ingested_at"
    assert body["latest_analysis"]["usage_log_id"] == 7
    assert model.call_args.kwargs["operation"] == "pr_analysis"
    assert model.call_args.kwargs["response_format"]["type"] == "json_schema"
    assert len(written) == 1 and isinstance(written[0], DocumentPrAnalysis)
    session.commit.assert_called_once()


@pytest.mark.parametrize("raw", ["{}", None, "I cannot do that"])
def test_unusable_answer_does_not_replace_previous_results(client, setup, raw):
    _, session, model, written = setup
    model.return_value.response_text = raw
    assert client.post(URL, json={"model": MODEL}).status_code == 502
    assert written == []
    session.execute.assert_not_called()
    session.commit.assert_not_called()


def test_rerun_replaces_proposed_signals_and_preserves_decisions(client, setup):
    _, session, model, written = setup
    saved = [
        DocumentPrSignal(id=1, analysis_id=2, document_id=5, status="confirmed", quote=QUOTE, kind="technique",
                         code="no_denial", details={}),
        DocumentPrSignal(id=2, analysis_id=3, document_id=5, status="rejected", quote=QUOTE, kind="technique",
                         code="reframing", details={}),
    ]
    session.scalars.return_value.all.side_effect = [saved, saved]
    model.return_value.response_text = json.dumps({
        "conflicts": [], "techniques": [
            {"code": code, "quote": quote, "who": "Rzecznik", "explanation": "Wyjaśnienie."}
            for code, quote in [("no_denial", QUOTE), ("reframing", QUOTE), ("memory_gap", OTHER_QUOTE)]
        ],
    })

    response = client.post(URL, json={"model": MODEL})

    assert response.status_code == 200
    statement = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert "DELETE FROM document_pr_signals" in str(statement)
    assert set(statement.params.values()) == {5, "proposed"}
    assert [row["analysis_id"] for row in response.get_json()["signals"]] == [2, 3]
    assert [row["status"] for row in response.get_json()["signals"]] == ["confirmed", "rejected"]
    assert len(written) == 2 and written[1].quote == OTHER_QUOTE
    assert written[1].analysis_id == written[0].id
    session.commit.assert_called_once()


def test_invalid_status_leaves_signal_untouched(client, setup):
    response = client.patch("/pr_signals/1", json={"status": ["invalid"]})
    assert response.status_code == 400
    setup[1].commit.assert_not_called()


def test_special_model_allowlist_requires_structured_outputs(monkeypatch):
    monkeypatch.setattr(registry.llm_model_store, "get_models", lambda: (
        ModelEntry(MODEL, "Special model", "openrouter", special_tasks=True),
        ModelEntry("ordinary", "Ordinary model", "cloudferro"),
        ModelEntry("special-unstructured", "Special but unstructured", "openai", special_tasks=True),
        ModelEntry("openrouter/other/unstructured", "Catalog says no", "openrouter", special_tasks=True),
    ))
    monkeypatch.setattr(registry, "_openrouter_enabled", lambda: True)
    monkeypatch.setattr(registry, "_database_prices", lambda models: {})
    monkeypatch.setattr(registry, "_openrouter_details", lambda model: {
        "supports_structured_outputs": model == MODEL,
    })

    assert [item["id"] for item in registry.selectable_models(routes.TASK)] == [MODEL]
    assert registry.is_selectable(MODEL, routes.TASK)
    for model in ("ordinary", "special-unstructured", "openrouter/other/unstructured"):
        assert not registry.is_selectable(model, routes.TASK)
        assert registry.is_selectable(model, "chapter_analysis")


def test_response_carries_the_cost_of_the_model_call(client, setup):
    doc, session, _, _ = setup
    usage = LlmUsageLog(cost_amount=decimal.Decimal("0.0125"), cost_currency="USD", cost_status="reported",
                        prompt_tokens=2000, completion_tokens=900)
    rows = {(Document, doc.id): doc, (LlmUsageLog, 7): usage}
    session.get.side_effect = lambda cls, key, **kw: rows.get((cls, key))

    cost = client.post(URL, json={"model": MODEL}).get_json()["latest_analysis"]["cost"]

    assert cost == {"amount": "0.0125", "currency": "USD", "status": "reported",
                    "prompt_tokens": 2000, "completion_tokens": 900}
