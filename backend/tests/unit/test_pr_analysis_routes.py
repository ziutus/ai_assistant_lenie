import datetime
import decimal
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy import create_engine, event, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from library import llm_model_registry as registry
from library import pr_analysis_routes as routes
from library.db.models import Document, DocumentPrAnalysis, DocumentPrSignal, LlmUsageLog, PromptTemplate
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
    session.scalar.return_value = None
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


def test_get_reports_request_size_before_a_run(client, setup):
    doc = setup[0]

    size = client.get(URL).get_json()["input"]

    assert size["words"] == size["sent_words"] == len(doc.text_md.split())
    assert size["characters"] == size["sent_characters"] == len(doc.text_md)
    assert size["estimated_input_tokens"] > len(doc.text_md) // 3
    assert size["max_output_tokens"] == 4000
    setup[2].assert_not_called()

    doc.is_private = True
    assert client.get(URL).get_json()["input"] is None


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
    assert body["latest_analysis"]["prompt_version"] == "pr_analysis-builtin"
    assert model.call_args.kwargs["operation"] == "pr_analysis"
    assert model.call_args.kwargs["response_format"]["type"] == "json_schema"
    assert len(written) == 1 and isinstance(written[0], DocumentPrAnalysis)
    assert model.call_args.kwargs["prompt_version"] == written[0].prompt_version == "pr_analysis-builtin"
    session.commit.assert_called_once()


def test_active_instructions_preserve_schema_and_grounding(client, setup):
    doc, session, model, written = setup
    doc.title = "Artykuł"
    session.scalar.return_value = PromptTemplate(id=4, variant="pr_analysis", version=3,
                                                 user_template="Nowe instrukcje dla {{ title }}.")
    model.return_value.response_text = json.dumps({
        "conflicts": [], "techniques": [
            {"code": "memory_gap", "quote": "Cytatu nie ma w artykule.", "who": "Rzecznik", "explanation": "Opis."},
        ],
    })
    response = client.post(URL, json={"model": MODEL})

    assert response.status_code == 200
    assert response.json["signals"] == []
    assert response.json["latest_analysis"]["rejected_count"] == 1
    assert response.json["latest_analysis"]["prompt_version"] == "pr_analysis-v3"
    assert written[0].prompt_version == model.call_args.kwargs["prompt_version"] == "pr_analysis-v3"
    prompt = model.call_args.args[0]
    assert prompt.startswith("Nowe instrukcje dla Artykuł.\n\nKody technik:")
    assert "Zwróć wyłącznie JSON:" in prompt
    assert QUOTE in prompt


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


@pytest.fixture
def overview_db(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE documents (id INTEGER PRIMARY KEY, title TEXT, url TEXT, document_type TEXT)"))
        conn.execute(text("CREATE TABLE document_pr_signals (document_id INTEGER, kind TEXT, status TEXT)"))
        DocumentPrAnalysis.__table__.create(conn)
        LlmUsageLog.__table__.create(conn)
        conn.execute(text("""
            INSERT INTO documents VALUES
                (1, 'Artykuł', 'https://example.test/article', 'webpage'),
                (2, 'Film', 'https://example.test/video', 'youtube'),
                (3, 'Link', 'https://example.test/link', 'link'),
                (4, 'Bez analizy', 'https://example.test/other', 'webpage')
        """))
        conn.execute(text("""
            INSERT INTO document_pr_signals VALUES
                (1, 'technique', 'proposed'), (1, 'version_conflict', 'confirmed'),
                (2, 'technique', 'proposed'), (2, 'absent_actor', 'proposed')
        """))
    with Session(engine) as session:
        for id_, document_id, amount, currency in [(1, 1, "0.25", "USD"), (2, 1, "0.5", "USD"), (3, 2, "1", "EUR")]:
            session.add(LlmUsageLog(id=id_, document_id=document_id, provider="test", model=MODEL,
                                    operation=routes.TASK, pricing_mode="per_token", cost_status="reported",
                                    cost_currency=currency, cost_amount=decimal.Decimal(amount), prompt_tokens=42))
        for id_, document_id in [(1, 1), (2, 1), (3, 2), (4, 3)]:
            session.add(DocumentPrAnalysis(
                id=id_, document_id=document_id, model=f"model-{id_}",
                created_at=datetime.datetime(2026, 12, 21, id_), reference_date=datetime.date(2026, 12, 20),
                reference_date_source="published_on", text_sha256="hash", truncated=False, rejected_count=0,
                usage_log_id=id_ if id_ < 4 else None, prompt_version=f"pr_analysis-v{id_}",
            ))
        session.commit()
        monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
        yield engine
    engine.dispose()


def test_overview_paginates_latest_runs_with_current_signals_and_total_historical_cost(client, overview_db):
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    event.listen(overview_db, "before_cursor_execute", capture)
    try:
        response = client.get("/pr_analyses?limit=1&offset=2")
    finally:
        event.remove(overview_db, "before_cursor_execute", capture)

    assert response.status_code == 200
    body = response.json
    assert body["total"] == 3 and body["waiting_for_review"] == 3
    assert {key: decimal.Decimal(value) for key, value in body["total_cost"].items()} == {
        "EUR": decimal.Decimal("1"), "USD": decimal.Decimal("0.75"),
    }
    assert len(queries) == 3
    row, = body["analyses"]
    assert (row["document_id"], row["title"], row["url"], row["document_type"]) == (
        1, "Artykuł", "https://example.test/article", "webpage",
    )
    assert (row["model"], row["created_at"], row["prompt_version"]) == ("model-2", "2026-12-21T02:00:00", "pr_analysis-v2")
    assert row["cost"] == {"amount": "0.5000000000", "currency": "USD", "status": "reported",
                           "prompt_tokens": 42, "completion_tokens": None}
    assert row["signals_by_status"] == {"proposed": 1, "confirmed": 1, "rejected": 0}
    assert row["signals_by_kind"] == {"technique": 1, "version_conflict": 1, "absent_actor": 0}

    first, = client.get("/pr_analyses?limit=1").json["analyses"]
    assert first["document_id"] == 3 and first["cost"] is None
    assert sum(first["signals_by_status"].values()) == 0


def test_overview_requires_both_filters_on_the_same_signal(client, overview_db):
    empty = client.get("/pr_analyses?kind=technique&status=confirmed").json
    assert empty["total"] == empty["waiting_for_review"] == 0
    assert empty["total_cost"] == {} and empty["analyses"] == []

    filtered = client.get("/pr_analyses?kind=technique&status=proposed&offset=1").json
    assert filtered["total"] == filtered["waiting_for_review"] == 2
    assert set(filtered["total_cost"]) == {"EUR", "USD"}
    row, = filtered["analyses"]
    assert row["document_id"] == 1 and row["signals_by_status"]["confirmed"] == 0


@pytest.mark.parametrize("query", ["kind=bad", "status=bad", "limit=101", "offset=-1", "offset=bad"])
def test_overview_rejects_invalid_filters_and_pagination(client, query):
    assert client.get(f"/pr_analyses?{query}").status_code == 400


def test_agent_reads_the_whole_text_and_imports_without_a_paid_call(monkeypatch):
    text = "Akapit pierwszy o zarzutach.\n\n" + "słowo " * 6000 + "\n\nRzecznik stanowczo zaprzeczył tym doniesieniom."
    doc = Document(id=5, document_type="webpage", is_private=False, text_md=text, title="Tytuł")
    session = Mock()
    session.get.side_effect = lambda cls, key, **kw: doc if cls is Document else None
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    saved = Mock(return_value=("ok", 200))
    monkeypatch.setattr(routes, "_store_result", saved)
    model = Mock()
    monkeypatch.setattr(routes.ai, "ai_ask", model)
    monkeypatch.setattr(routes.prompt_templates, "get_active",
                        lambda *_: routes.prompt_templates.builtin("pr_analysis", "pr_analysis"))
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    client = app.test_client()

    prompt = client.get("/document/5/pr_analysis/prompt").get_json()
    assert len(prompt["prompts"]) > 1
    assert "stanowczo zaprzeczył" in prompt["prompts"][-1]
    technique = {"code": "no_denial", "who": "rzecznik", "quote": "Rzecznik stanowczo zaprzeczył tym doniesieniom.",
                 "explanation": "x"}
    body = {"model": "claude-code/test", "prompt_version": prompt["prompt_version"],
            "text_sha256": prompt["text_sha256"], "conflicts": [], "techniques": [technique]}

    assert client.post("/document/5/pr_analysis/import", json={**body, "model": "openrouter/x"}).status_code == 400
    assert client.post("/document/5/pr_analysis/import", json={**body, "text_sha256": "0"}).status_code == 409
    saved.assert_not_called()
    assert client.post("/document/5/pr_analysis/import", json=body).status_code == 200
    result, usage_log_id = saved.call_args.args[3:5]
    assert (result["truncated"], len(result["techniques"]), usage_log_id) == (False, 1, None)
    model.assert_not_called()
