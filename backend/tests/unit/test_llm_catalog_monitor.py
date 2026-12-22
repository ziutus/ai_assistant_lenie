"""Offline catalog lifecycle tests against real SQLAlchemy persistence."""

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from library import llm_catalog_monitor as monitor
from library.db.models import LlmCatalogModel, LlmCatalogProvider, LlmModel, LlmPricing


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://")
    for model in (LlmModel, LlmPricing, LlmCatalogModel, LlmCatalogProvider):
        model.__table__.create(engine)
    monkeypatch.setattr(monitor.default_models, "DEFAULT_LLM_MODEL", "Bielik")
    with Session(engine) as session:
        yield session
    engine.dispose()


def item(**kwargs):
    return dict(currency="EUR", context_length=32768, deprecation_date=None,
                input_price_per_million=Decimal("0.2"), output_price_per_million=Decimal("0.3"), **kwargs)


def model(db, name="Bielik", provider="cloudferro", **kwargs):
    row = LlmModel(model_id=name, provider=provider, label=name, **kwargs)
    db.add(row)
    db.commit()
    return row


def fetch(monkeypatch, cloud=None, router=None):
    monkeypatch.setattr(monitor, "_fetch", lambda provider:
                        (cloud if cloud is not None else {"speakleash/Bielik": item()})
                        if provider == "cloudferro" else (router if router is not None else {"unrelated": item()}))


def test_baseline_new_ack_and_returning_model(db, monkeypatch):
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    assert monitor.alerts(db) == []
    initial = db.scalar(select(LlmCatalogModel))
    assert initial.acknowledged_at
    later = initial.first_seen_at + dt.timedelta(hours=1)
    monkeypatch.setattr(monitor, "_now", lambda: later)
    fetch(monkeypatch, cloud={"speakleash/Bielik": item(), "vendor/new": item()})
    monitor.check_catalogs(db)
    new = next(a for a in monitor.alerts(db) if a["kind"] == "new")
    row = db.get(LlmCatalogModel, new["catalog_id"])
    row.acknowledged_at = later
    db.commit()
    assert monitor.alerts(db) == []
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    assert row.missing_since == later
    fetch(monkeypatch, cloud={"speakleash/Bielik": item(), "vendor/new": item()})
    monitor.check_catalogs(db)
    assert row.missing_since is None and row.first_seen_at == later
    assert monitor.alerts(db) == []


@pytest.mark.parametrize("name", ["Bielik", "speakleash/Bielik", "google/gemma-4-31B-it"])
def test_retirement_matches_full_and_short_ids(db, monkeypatch, name):
    row = model(db, name)
    key = name if "/" in name else "speakleash/" + name
    value = item()
    value["deprecation_date"] = dt.date(2026, 12, 31)
    fetch(monkeypatch, cloud={key: value})
    invalidate = MagicMock()
    monkeypatch.setattr(monitor.llm_model_store, "invalidate_cache", invalidate)
    monitor.check_catalogs(db)
    assert row.status == "deprecated" and row.retires_on == value["deprecation_date"]
    invalidate.assert_called_once()
    alert = next(a for a in monitor.alerts(db) if a["kind"] == "retiring")
    assert alert["days_left"] == (value["deprecation_date"] - monitor._now().date()).days


def test_retired_default_still_warns_without_mutating_retired_row(db, monkeypatch):
    row = model(db, status="retired", retires_on=dt.date(2026, 12, 31))
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    assert row.status == "retired"
    assert [a["kind"] for a in monitor.alerts(db)] == ["retiring"]
    monkeypatch.setattr(monitor.default_models, "DEFAULT_LLM_MODEL", "other")
    assert monitor.alerts(db) == []


@pytest.mark.parametrize("failure", [None, RuntimeError("secret"), SystemExit(1)])
def test_failed_empty_fetch_preserves_snapshot_and_success_time(db, monkeypatch, failure):
    model(db)
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    row = db.scalar(select(LlmCatalogModel))
    state = db.get(LlmCatalogProvider, "cloudferro")
    success = state.last_success_at

    def failed(provider):
        if provider == "openrouter":
            return {"other": item()}
        if failure is not None:
            raise failure
        return {}

    monkeypatch.setattr(monitor, "_fetch", failed)
    monitor.check_catalogs(db)
    assert row.missing_since is None and state.last_success_at == success
    assert "secret" not in state.last_error
    assert [a["kind"] for a in monitor.alerts(db)] == ["check_failed"]
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    assert state.last_error is None


def test_first_failure_does_not_establish_baseline(db, monkeypatch):
    fetch(monkeypatch, cloud={})
    monitor.check_catalogs(db)
    assert db.get(LlmCatalogProvider, "cloudferro").baseline_at is None
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    assert monitor.alerts(db) == []


def test_missing_including_never_observed_and_openrouter_filter(db, monkeypatch):
    model(db)
    model(db, "openrouter/vendor/used", "openrouter")
    fetch(monkeypatch, router={"vendor/used": item(), "vendor/ignored": item()})
    monitor.check_catalogs(db)
    assert len(db.scalars(select(LlmCatalogModel)).all()) == 2
    model(db, "never-listed")
    fetch(monkeypatch, cloud={"other": item()}, router={"vendor/ignored": item()})
    monitor.check_catalogs(db)
    missing = {a["model_id"] for a in monitor.alerts(db) if a["kind"] == "missing"}
    assert missing == {"Bielik", "never-listed", "openrouter/vendor/used"}


def test_price_comparison_and_stale_check(db, monkeypatch):
    model(db)
    fetch(monkeypatch)
    monitor.check_catalogs(db)
    row = LlmPricing(provider="cloudferro", model="Bielik", pricing_version="test", pricing_mode="per_token",
                     currency="EUR", effective_from=dt.date(2020, 1, 1), input_price_per_million=Decimal("0.1"),
                     output_price_per_million=Decimal("0.3"))
    db.add(row)
    db.commit()
    assert [a["kind"] for a in monitor.alerts(db)] == ["price"]
    row.currency = "USD"
    db.commit()
    assert monitor.alerts(db) == []
    row.currency = "EUR"
    row.pricing_mode = "per_request"
    db.commit()
    assert monitor.alerts(db) == []
    state = db.get(LlmCatalogProvider, "cloudferro")
    state.last_success_at -= dt.timedelta(days=4)
    db.commit()
    assert [a["kind"] for a in monitor.alerts(db)] == ["stale"]


def test_cloudferro_fetch_conversion_and_auth(monkeypatch):
    response = MagicMock()
    response.json.return_value = {"data": [{"id": "vendor/model", "context_length": 100,
        "deprecation_date": "2026-12-31T23:59:59Z", "pricing": {"input": "0.0000002", "output": "0.0000003"}}]}
    get = MagicMock(return_value=response)
    monkeypatch.setattr(monitor.requests, "get", get)
    monkeypatch.setattr(monitor, "load_config", lambda: SimpleNamespace(require=lambda key: "test-key"))
    value = monitor._fetch("cloudferro")["vendor/model"]
    assert value["input_price_per_million"] == Decimal("0.200000")
    assert value["output_price_per_million"] == Decimal("0.300000")
    assert value["deprecation_date"] == dt.date(2026, 12, 31)
    assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer test-key"}
    assert get.call_args.kwargs["timeout"] == 15


def test_openrouter_fetch_does_not_use_stale_cache(monkeypatch):
    monkeypatch.setattr(monitor.openrouter_catalog, "_fetch", MagicMock(side_effect=RuntimeError("offline")))
    with pytest.raises(RuntimeError):
        monitor._fetch("openrouter")


def test_job_and_daily_schedule(monkeypatch):
    import worker
    from library.job_queue import JOB_TYPES

    assert "model_catalog_check" in JOB_TYPES
    session = MagicMock()
    check = MagicMock(return_value={"cloudferro": {"models": 2}})
    monkeypatch.setattr(monitor, "check_catalogs", check)
    assert worker.execute(session, SimpleNamespace(type="model_catalog_check")) == check.return_value
    check.assert_called_once_with(session)
    session.scalars.return_value.all.return_value = [SimpleNamespace(
        id="model_catalog_check", enabled=True, timezone="Europe/Warsaw", times=["04:15"],
    )]
    enqueue = MagicMock()
    monkeypatch.setattr(worker, "enqueue", enqueue)
    worker.scheduler(session, dt.datetime(2026, 12, 11, 3, 15, tzinfo=dt.timezone.utc))
    enqueue.assert_called_once_with(session, "model_catalog_check", idempotency_key="model_catalog_check:2026-12-11")


def test_migration_schema_schedule_and_downgrade(monkeypatch):
    import importlib.util
    import io
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).parents[2] / "alembic/versions/f8b2d6a4c901_llm_catalog_monitor.py"
    spec = importlib.util.spec_from_file_location("catalog_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    output = io.StringIO()
    context = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})
    monkeypatch.setattr(migration, "op", Operations(context))
    migration.upgrade()
    sql = output.getvalue()
    assert migration.down_revision == "e7a3c9d15b24"
    assert "UNIQUE (provider, model_id)" in sql
    assert "INSERT INTO scheduled_tasks" in sql and "04:15" in sql
    for model in (LlmCatalogModel, LlmCatalogProvider):
        assert f"CREATE TABLE {model.__tablename__}" in sql
        assert all(column.name in sql for column in model.__table__.columns)
    migration.downgrade()
    assert "DELETE FROM jobs WHERE type = 'model_catalog_check'" in output.getvalue()
    assert "DROP TABLE llm_catalog_models" in output.getvalue()


def test_retirement_of_the_embedding_model_outside_the_allowlist_is_reported(db, monkeypatch):
    monkeypatch.setattr(monitor, "load_config", lambda: {"EMBEDDING_MODEL": "BAAI/embed"})
    retiring = dict(item(), deprecation_date=dt.date(2027, 1, 31))
    fetch(monkeypatch, cloud={"BAAI/embed": retiring, "vendor/unused": retiring})
    monitor.check_catalogs(db)
    assert [a["model_id"] for a in monitor.alerts(db) if a["kind"] == "retiring"] == ["BAAI/embed"]
