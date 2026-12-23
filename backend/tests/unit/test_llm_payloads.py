"""Offline audit contract: real SQLite transactions, provider and HTTP boundaries."""

import json
import ast
import importlib.util
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask, g
from sqlalchemy import create_engine, event, func, null, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from library import ai, fabryka_client, llm_cost_routes
from library.db.models import LlmCallPayload, LlmPricing, LlmUsageLog
from library.llm_usage import payloads, recorder

MODEL = "Bielik-11B-v3.0-Instruct"


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE documents (id INTEGER PRIMARY KEY, title TEXT, is_private BOOLEAN NOT NULL DEFAULT 0)"))
        conn.execute(text("INSERT INTO documents (id, title) VALUES (42, 'Article')"))
        conn.execute(text("CREATE TABLE document_analysis_jobs (id TEXT PRIMARY KEY, run_id INTEGER)"))
        # SQLite only autoincrements INTEGER primary keys; production usage ids are BIGINT.
        for table in (LlmPricing.__table__, LlmUsageLog.__table__, LlmCallPayload.__table__):
            conn.execute(text(str(CreateTable(table).compile(engine)).replace("BIGINT", "INTEGER")))
    monkeypatch.setattr(payloads, "load_config", lambda: {})
    monkeypatch.setattr(payloads, "get_session", lambda: Session(engine))
    original = recorder.record_llm_usage
    monkeypatch.setattr(recorder, "record_llm_usage", lambda **kw: original(**kw, session_factory=lambda: Session(engine)))
    with Session(engine) as session:
        monkeypatch.setattr(llm_cost_routes, "get_scoped_session", lambda: session)
        yield session
    engine.dispose()


@pytest.fixture
def provider(monkeypatch):
    from library.api.cloudferro.sherlock import sherlock

    call = Mock(return_value=SimpleNamespace(response_text='  {"raw": true}\n', prompt_tokens=12,
                                            completion_tokens=3, total_tokens=15))
    monkeypatch.setattr(sherlock, "sherlock_get_completion", call)
    return call


def build(**kw):
    return payloads.build_payload(**{"system_prompt": "system", "request_text": "request",
                                    "response_text": "response", "error": None, "request_extra": {}, **kw})


def test_ai_roundtrip(db, provider):
    result = ai.ai_ask("Full question", MODEL, system_prompt="System", document_id=42)
    row = db.scalar(select(LlmCallPayload))
    assert row.usage_log_id == result.usage.usage_log_id
    assert row.document_id == 42 and row.operation == "ai_ask"
    assert row.system_prompt == "System" and row.request_text == "Full question"
    assert row.response_text == '  {"raw": true}\n'
    assert row.request_extra == {"response_format": None, "temperature": 0.7, "max_token_count": 4096}
    assert db.scalar(select(func.count()).select_from(LlmUsageLog)) == 1


@pytest.mark.parametrize("opt_out,flag", [(True, "true"), (False, "false")])
def test_disabled_keeps_usage(db, provider, monkeypatch, opt_out, flag):
    monkeypatch.setattr(payloads, "load_config", lambda: {"LLM_PAYLOAD_STORE": flag})
    result = ai.ai_ask("private", MODEL, store_payload=not opt_out)
    assert result.usage.usage_log_id
    assert db.scalar(select(func.count()).select_from(LlmCallPayload)) == 0


def test_provider_exception_keeps_prompt_error_and_usage(db, provider):
    exc = RuntimeError("Provider failed")
    provider.side_effect = exc
    with pytest.raises(RuntimeError) as raised:
        ai.ai_ask("Question", MODEL, prompt_version="pr_analysis-v2")
    assert raised.value is exc
    row = db.scalar(select(LlmCallPayload))
    assert row.request_text == "Question" and row.response_text is None and row.error == str(exc)
    usage = db.get(LlmUsageLog, row.usage_log_id)
    assert not usage.success and usage.error_code == "RuntimeError"
    assert usage.prompt_version == "pr_analysis-v2"


def test_real_savepoint_failure_preserves_usage_and_ai_result(db, provider, monkeypatch):
    original = payloads.build_payload
    monkeypatch.setattr(payloads, "build_payload", lambda **kw: {**original(**kw), "request_truncated": null()})
    # Actual NOT NULL violation inside the payload INSERT, not a mocked storage function.
    response = ai.ai_ask("Question", MODEL)
    assert response.response_text == provider.return_value.response_text
    assert db.get(LlmUsageLog, response.usage.usage_log_id) is not None
    assert db.scalar(select(func.count()).select_from(LlmCallPayload)) == 0


def test_payload_shares_outer_transaction(db):
    db.execute(text("UPDATE documents SET title='changed' WHERE id=42"))
    assert payloads.store_payload(db, usage_log_id=None, document_id=42, operation="test",
                                 provider="test", model="test", payload=build())
    db.rollback()
    assert db.scalar(select(func.count()).select_from(LlmCallPayload)) == 0
    assert db.scalar(text("SELECT title FROM documents WHERE id=42")) == "Article"


@pytest.mark.parametrize("field,flag", [("system_prompt", "request_truncated"), ("request_text", "request_truncated"),
                                       ("response_text", "response_truncated"), ("error", "response_truncated")])
def test_text_limits(field, flag):
    value = "x" * payloads.MAX_FIELD_CHARS
    assert not build(**{field: value})[flag]
    result = build(**{field: value + "x"})
    assert result[field] == value and result[flag]


@pytest.mark.parametrize("extra", [{"bad": object()}, {"bad": float("nan")}, {"bad": {1, 2}}])
def test_invalid_extra_is_omitted(extra):
    assert build(request_extra=extra)["request_extra"] is None


def test_image_never_stored(db, provider):
    ai.ai_ask("Describe", "google/gemma-4-31B-it", image_base64="PRIVATE_BASE64")
    row = db.scalar(select(LlmCallPayload))
    assert row.request_text == "Describe" and row.request_extra["image"] == "omitted"
    assert "PRIVATE_BASE64" not in str({key: value for key, value in vars(row).items()})


def test_retention_only_old_payloads(db, provider, monkeypatch):
    for _ in range(2):
        ai.ai_ask("Question", MODEL)
    rows = db.scalars(select(LlmCallPayload).order_by(LlmCallPayload.id)).all()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows[0].created_at = now - timedelta(days=11)
    rows[1].created_at = now - timedelta(days=9)
    db.commit()
    monkeypatch.setattr(payloads, "load_config", lambda: {"LLM_PAYLOAD_RETENTION_DAYS": "10"})
    assert payloads.delete_expired_llm_payloads() == 1
    assert db.scalars(select(LlmCallPayload.id)).all() == [rows[1].id]
    assert db.scalar(select(func.count()).select_from(LlmUsageLog)) == 2


@pytest.mark.parametrize("value", [None, "invalid", 0, -1])
def test_retention_invalid_defaults(monkeypatch, value):
    monkeypatch.setattr(payloads, "load_config", lambda: {"LLM_PAYLOAD_RETENTION_DAYS": value})
    assert payloads.retention_days() == 30


def test_missing_config_and_failed_standalone_never_raise(monkeypatch):
    monkeypatch.setattr(payloads, "load_config", Mock(side_effect=SystemExit(1)))
    assert payloads.payload_enabled() and payloads.retention_days() == 30
    monkeypatch.setattr(payloads, "get_session", Mock(side_effect=SystemExit(1)))
    assert payloads.store_payload_standalone(operation="test", provider="test", model="test", payload=build()) is None


@pytest.fixture
def client(db):
    app = Flask(__name__)
    app.register_blueprint(llm_cost_routes.bp)

    @app.before_request
    def auth():
        g.auth = SimpleNamespace(kind=app.config.get("KEY_KIND", "user"))

    return app.test_client()


def test_payload_endpoint_and_bulk_has_payload(db, provider, client):
    first = ai.ai_ask("question", MODEL, document_id=42).usage.usage_log_id
    second = ai.ai_ask("private", MODEL, document_id=42, store_payload=False).usage.usage_log_id
    usage = db.get(LlmUsageLog, first)
    usage.cost_amount, usage.cost_currency = Decimal("0.1234567890"), "USD"
    db.commit()
    assert client.get("/llm_usage/999/payload").status_code == 404
    response = client.get(f"/llm_usage/{first}/payload")
    assert response.status_code == 200
    assert response.json["usage"]["cost_amount"] == "0.1234567890"
    assert response.json["payload"]["response_text"] == provider.return_value.response_text
    datetime.fromisoformat(response.json["payload"]["created_at"])
    assert client.get(f"/llm_usage/{second}/payload").json["payload"] is None
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    event.listen(db.bind, "before_cursor_execute", capture)
    try:
        result = client.get("/llm_costs?document_id=42")
    finally:
        event.remove(db.bind, "before_cursor_execute", capture)
    assert result.status_code == 200
    assert {row["id"]: row["has_payload"] for row in result.json["calls"]} == {first: True, second: False}
    assert len([sql for sql in queries if "llm_call_payloads" in sql]) == 1
    client.application.config["KEY_KIND"] = "service"
    assert client.get(f"/llm_usage/{first}/payload").status_code == 200
    client.application.config["KEY_KIND"] = "read_only"
    assert client.get(f"/llm_usage/{first}/payload").status_code == 403


def test_cost_report_groups_by_operation_and_prompt_version(db, provider, client):
    for operation, version, currency, amount in [
        ("pr_analysis", "pr_analysis-v1", "USD", "0.1"),
        ("pr_analysis", "pr_analysis-v1", "USD", "0.2"),
        ("pr_analysis", "pr_analysis-v1", "EUR", "0.3"),
        ("pr_analysis", "pr_analysis-v2", "USD", "0.4"),
        ("ai_ask", None, None, None),
    ]:
        result = ai.ai_ask("Question", MODEL, document_id=42, operation=operation, prompt_version=version)
        usage = db.get(LlmUsageLog, result.usage.usage_log_id)
        assert usage.prompt_version == version
        usage.cost_amount = Decimal(amount) if amount else None
        usage.cost_currency = currency
        db.commit()
    ai.ai_ask("Other scope", MODEL, operation="pr_analysis", prompt_version="pr_analysis-v3")
    provider.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        ai.ai_ask("Question", MODEL, document_id=42, operation="pr_analysis", prompt_version="pr_analysis-v2")

    response = client.get("/llm_costs?document_id=42")
    assert response.status_code == 200
    rows = {(row["operation"], row["prompt_version"], row["currency"]): row for row in response.json["prompt_versions"]}
    assert len(rows) == 5
    row = rows["pr_analysis", "pr_analysis-v1", "USD"]
    assert (row["calls"], row["tokens"], row["failed_calls"], Decimal(row["cost"])) == (2, 30, 0, Decimal("0.3"))
    assert rows["pr_analysis", "pr_analysis-v1", "EUR"]["calls"] == 1
    assert rows["pr_analysis", "pr_analysis-v2", "USD"]["cost"] == "0.4000000000"
    failed = rows["pr_analysis", "pr_analysis-v2", None]
    assert (failed["calls"], failed["tokens"], failed["failed_calls"], failed["cost"]) == (1, 0, 1, None)
    assert rows["ai_ask", None, None]["calls"] == 1


@pytest.mark.parametrize("route", ["basal", "decisions"])
def test_entity_decisions_store_complete_raw_envelope(db, monkeypatch, route):
    from library.entity_sense_classifier import SenseProvider

    config = {"FABRYKA_API_KEY": "fake", "OPENROUTER_API_KEY": "fake", "OPENROUTER_ENABLED": True}
    monkeypatch.setattr("library.config_loader.load_config", lambda: config)
    monkeypatch.setattr("library.entity_sense_classifier._daily_calls", lambda: 0)
    events = Mock()
    monkeypatch.setattr("library.external_service_events.record_external_service_event", events)
    raw = ' {"answers":{"sense":{"choice":"kraj","confidence":0.95}},"usage":{"tokens":17}}\n'
    response = Mock(status_code=200, text=raw)
    response.json.return_value = json.loads(raw)
    monkeypatch.setattr(fabryka_client.requests, "post", Mock(return_value=response))
    service = SenseProvider()
    args = ({"entity_text": "Salvador", "country": "Salwador"}, "context", "title", 42, config)
    result = service.basal(*args) if route == "basal" else service.decisions("decision-model", *args)
    assert result["sense"] == "kraj"
    row = db.scalar(select(LlmCallPayload))
    assert row.response_text == raw and row.document_id == 42 and row.usage_log_id is None
    assert row.provider == ("fabryka" if route == "basal" else "openrouter-decisions")
    assert row.request_extra["state"]["candidate"] == "Salvador"
    assert "sense" in row.request_extra["questions"] and row.operation == "ner_entity_sense_decision"
    assert row.request_extra["prompt_version"] == result["prompt_version"] == "ner_entity_sense_decision-builtin"
    assert events.call_args.kwargs["prompt_version"] == result["prompt_version"]


def test_decision_failure_and_global_opt_out(db, monkeypatch):
    monkeypatch.setattr(fabryka_client, "_api_key", lambda: "test")
    monkeypatch.setattr("library.external_service_events.record_external_service_event", Mock())
    response = Mock(status_code=429, text='{"error":"quota"}')
    monkeypatch.setattr(fabryka_client.requests, "post", Mock(return_value=response))
    for enabled in (True, False):
        monkeypatch.setattr(payloads, "load_config", lambda: {"LLM_PAYLOAD_STORE": enabled})
        with pytest.raises(fabryka_client.FabrykaRateLimited):
            fabryka_client.yes_probability("Article", "Matches?")
    rows = db.scalars(select(LlmCallPayload)).all()
    assert len(rows) == 1 and rows[0].error and rows[0].response_text == response.text


def test_migration_roundtrip_and_foreign_keys():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    path = Path(__file__).parents[2] / "alembic/versions/8b6f2d9a0c41_llm_call_payloads.py"
    spec = importlib.util.spec_from_file_location("payload_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=ON"))
        conn.execute(text("CREATE TABLE documents (id INTEGER PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE llm_usage_logs (id INTEGER PRIMARY KEY)"))
        migration.op = Operations(MigrationContext.configure(conn))
        migration.upgrade()
        assert len(inspect(conn).get_indexes("llm_call_payloads")) == 3
        conn.execute(text("INSERT INTO documents VALUES (42)"))
        conn.execute(text("INSERT INTO llm_usage_logs VALUES (1)"))
        conn.execute(text("INSERT INTO llm_call_payloads (usage_log_id, document_id, operation, provider, model) "
                          "VALUES (1, 42, 'test', 'test', 'test')"))
        conn.execute(text("DELETE FROM documents"))
        conn.execute(text("DELETE FROM llm_usage_logs"))
        assert conn.execute(text("SELECT usage_log_id, document_id FROM llm_call_payloads")).one() == (None, None)
        migration.downgrade()
        assert "llm_call_payloads" not in inspect(conn).get_table_names()
    engine.dispose()


@pytest.mark.parametrize("module,operations", [
    ("library/contact_photos.py", {"contact_photo_description", "contact_photo_classification"}),
    ("library/address_parsing.py", {"address_parse"}),
    ("library/ai_intent_parser.py", {"intent_parsing"}),
    ("imports/whatsapp_neighbor_profiles.py", {"whatsapp_neighbor_profile"}),
])
def test_private_call_sites_explicitly_opt_out(module, operations):
    tree = ast.parse((Path(__file__).parents[2] / module).read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ai_ask":
            keywords = {kw.arg: kw.value for kw in node.keywords}
            assert ast.literal_eval(keywords["store_payload"]) is False
            found.add(ast.literal_eval(keywords["operation"]))
    assert found == operations


@pytest.mark.parametrize("document_id,private,stored", [
    (42, False, True), (42, True, False), (None, True, True),
])
def test_private_document_content_is_not_retained(db, document_id, private, stored):
    db.execute(text("UPDATE documents SET is_private = :private WHERE id = 42"), {"private": private})
    row_id = payloads.store_payload(db, usage_log_id=None, document_id=document_id, operation="test",
                                    provider="test", model="test",
                                    payload=payloads.build_payload(system_prompt=None, request_text="secret",
                                                                   response_text="ok", error=None, request_extra={}))
    assert (row_id is not None) is stored


def test_decision_storage_failure_preserves_answer(db, monkeypatch):
    monkeypatch.setattr(fabryka_client, "_api_key", lambda: "test")
    monkeypatch.setattr("library.external_service_events.record_external_service_event", Mock())
    response = Mock(status_code=200, text='{"answers":{"match":{"noul":0.9}}}')
    response.json.return_value = json.loads(response.text)
    monkeypatch.setattr(fabryka_client.requests, "post", Mock(return_value=response))
    monkeypatch.setattr(payloads, "get_session", Mock(side_effect=RuntimeError("database down")))
    assert fabryka_client.yes_probability("Article", "Matches?") == 0.9


def test_document_payloads_filter_pagination_and_standalone(db, provider, client):
    usage_id = ai.ai_ask("question", MODEL, document_id=42).usage.usage_log_id
    linked = db.scalar(select(LlmCallPayload))
    linked.created_at = datetime(2026, 1, 3)
    standalone = LlmCallPayload(document_id=42, operation="entity_sense_decision", provider="fabryka",
                                model="basal", created_at=datetime(2026, 1, 2), **build())
    narrative = LlmCallPayload(document_id=42, operation="narrative_decision", provider="fabryka",
                              model="basal", created_at=datetime(2026, 1, 2), **build(error="failed"))
    unrelated = LlmCallPayload(document_id=43, operation="entity_sense_decision", provider="fabryka",
                              model="basal", **build())
    db.add_all([standalone, narrative, unrelated])
    db.commit()

    assert client.get("/document/999/llm_payloads").status_code == 404
    response = client.get("/document/42/llm_payloads")
    assert response.status_code == 200 and response.json["total"] == 3
    rows = response.json["payloads"]
    assert [row["id"] for row in rows] == [linked.id, narrative.id, standalone.id]
    assert rows[0]["usage_log_id"] == usage_id
    assert rows[2] == {"id": standalone.id, "usage_log_id": None, "operation": "entity_sense_decision",
                       "provider": "fabryka", "model": "basal", "created_at": "2026-01-02T00:00:00", **build()}
    filtered = client.get("/document/42/llm_payloads?operation=entity_sense_decision").json
    assert filtered == {"payloads": [rows[2]], "total": 1}
    assert client.get("/document/42/llm_payloads?operation=entity_sense").json == {"payloads": [], "total": 0}
    assert client.get("/document/42/llm_payloads?limit=1&offset=1").json == {"payloads": [rows[1]], "total": 3}
    assert client.get("/document/42/llm_payloads?limit=100&offset=3").json == {"payloads": [], "total": 3}
    assert client.get("/document/42/llm_payloads?operation=entity_sense_decision&offset=1").json == {
        "payloads": [], "total": 1,
    }


def test_document_payloads_default_limit_and_empty_document(db, client):
    assert client.get("/document/42/llm_payloads").json == {"payloads": [], "total": 0}
    db.add_all([LlmCallPayload(document_id=42, operation="narrative_decision", provider="fabryka",
                              model="basal", **build()) for _ in range(21)])
    db.commit()
    response = client.get("/document/42/llm_payloads").json
    assert response["total"] == 21 and len(response["payloads"]) == 20


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "limit=-1", "limit=abc", "limit=1.5", "limit=",
                                   "offset=-1", "offset=abc", "offset=1.5", "offset=",
                                   "offset=9223372036854775808"])
def test_document_payloads_invalid_parameters(client, query):
    assert client.get(f"/document/42/llm_payloads?{query}").status_code == 400


@pytest.mark.parametrize("kind,status", [("user", 200), ("service", 200), ("read_only", 403)])
def test_document_payloads_authorization(client, kind, status):
    client.application.config["KEY_KIND"] = kind
    assert client.get("/document/42/llm_payloads").status_code == status


def test_document_payloads_requires_authentication(db):
    app = Flask(__name__)
    app.register_blueprint(llm_cost_routes.bp)
    assert app.test_client().get("/document/42/llm_payloads").status_code == 401


@pytest.mark.parametrize("entry_point", ["detect_document_countries", "apply_tags", "apply_tags_with_run"])
def test_country_detection_attaches_document_to_usage_and_payload(db, monkeypatch, entry_point):
    from library.db.models import Document
    from library.document_analysis_service import _apply_tags
    from library.document_countries import detect_document_countries
    from library.llm_usage.context import current_usage_context, llm_usage_context

    doc = SimpleNamespace(id=42, title="Article", text_md=None, text="Haiti.", tags="topic")
    monkeypatch.setattr(Document, "get_by_id", lambda *args: doc)
    monkeypatch.setattr("library.entity_service.apply_channel_glossary_text", lambda session, doc_id, value: value)
    monkeypatch.setattr("library.country_detection_audit.record_detection", Mock(return_value=1))
    monkeypatch.setattr("library.article_tagging._tagging_model", lambda: MODEL)
    monkeypatch.setattr("library.article_tagging.tag_article_with_llm", lambda *args, **kwargs: [])

    def fake_ai_ask(query, *, model, operation, **kwargs):
        usage = recorder.record_llm_usage(
            operation=operation, provider="cloudferro", model=model,
            payload=build(request_text=query, response_text="Haiti"),
        )
        return SimpleNamespace(response_text="Haiti", usage=usage)

    ask = Mock(side_effect=fake_ai_ask)
    monkeypatch.setattr(ai, "ai_ask", ask)
    run_id = 91 if entry_point == "apply_tags_with_run" else None
    job_id = "test-job" if run_id else None
    with llm_usage_context(analysis_job_id=job_id, analysis_run_id=run_id):
        if entry_point == "detect_document_countries":
            assert detect_document_countries(db, doc.id)["added"] == ["haiti"]
        else:
            _apply_tags(doc, doc.text)
        assert current_usage_context() == (None, job_id, run_id)
    ask.assert_called_once()
    assert ask.call_args.kwargs["operation"] == "infrastructure_relevance"
    usage = db.scalar(select(LlmUsageLog))
    payload = db.scalar(select(LlmCallPayload))
    assert usage.document_id == payload.document_id == doc.id
    assert usage.analysis_run_id == run_id and usage.analysis_job_id == job_id
    assert payload.usage_log_id == usage.id and payload.response_text == "Haiti"
    assert "kraj-haiti" in doc.tags


@pytest.mark.parametrize("document_id", [None, 7, 42])
@pytest.mark.parametrize("raises", [False, True])
def test_document_usage_context_preserves_and_restores(monkeypatch, document_id, raises):
    from library.llm_usage import context

    with context.llm_usage_context(document_id=7, analysis_job_id="job", analysis_run_id=91):
        original = context.llm_usage_context
        calls = Mock(wraps=original)
        monkeypatch.setattr(context, "llm_usage_context", calls)
        try:
            with context.document_usage_context(document_id):
                assert context.current_usage_context() == (document_id or 7, "job", 91)
                if raises:
                    raise ValueError("test")
        except ValueError:
            assert raises
        assert context.current_usage_context() == (7, "job", 91)
        assert calls.call_count == (1 if document_id == 42 else 0)
    assert context.current_usage_context() == (None, None, None)


def test_document_usage_context_without_outer_context():
    from library.llm_usage.context import current_usage_context, document_usage_context

    with document_usage_context(42):
        assert current_usage_context() == (42, None, None)
    assert current_usage_context() == (None, None, None)
