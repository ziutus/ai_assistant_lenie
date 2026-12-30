"""Shared cost ledger (ADR-043) on in-memory SQLite."""

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from library.llm_usage import ledger  # noqa: E402

WHEN = datetime.datetime(2026, 12, 30, 12, 0, 0, 5)


def log(row_id=1, cost="0.5", status="estimated", called_at=WHEN):
    return SimpleNamespace(
        id=row_id, called_at=called_at, provider="cloudferro", model="m", operation="op", prompt_tokens=1,
        completion_tokens=2, total_tokens=3, cost_amount=None if cost is None else Decimal(cost),
        cost_currency=None if cost is None else "EUR", cost_status=status, success=True,
    )


@pytest.fixture
def engine(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    ledger.metadata.create_all(engine)
    monkeypatch.setattr(ledger, "database_name", lambda: "lenie-costs")
    monkeypatch.setattr(ledger, "_engine", lambda database: engine)
    for name in ("LENIE_SLOT", "LLM_LEDGER_ENVIRONMENT", "LENIE_BRANCH"):
        monkeypatch.delenv(name, raising=False)
    return engine


def stored(engine):
    with engine.connect() as connection:
        return connection.execute(select(ledger.entries)).all()


def test_same_call_is_stored_once_and_keeps_its_environment(engine, monkeypatch):
    monkeypatch.setenv("LENIE_SLOT", "2")
    monkeypatch.setenv("LENIE_BRANCH", "feat/x")
    ledger.record(log(cost=None, status="unknown"))
    ledger.upsert(engine, [ledger.entry(log(cost="0.25"), "prod", None)])

    [row] = stored(engine)
    assert (row.environment, row.branch, row.cost_status) == ("slot2", "feat/x", "estimated")
    assert row.cost_amount == Decimal("0.25")


def test_environment_and_totals(engine, monkeypatch):
    ledger.record(log(1))
    monkeypatch.setenv("LLM_LEDGER_ENVIRONMENT", "prod")
    ledger.record(log(2))
    ledger.record(log(3, called_at=WHEN - datetime.timedelta(days=40)))

    since = WHEN - datetime.timedelta(days=1)
    result = ledger.totals(since, None)
    assert [(r["environment"], r["calls"]) for r in result["rows"]] == [("dev", 1), ("prod", 1)]
    assert [(c, Decimal(a)) for c, a in ledger.provider_amounts("cloudferro", since)] == [("EUR", Decimal("1.0"))]


def test_off_and_unreachable_ledger_never_raise(engine, monkeypatch):
    def boom(database):
        raise OSError("no route")

    monkeypatch.setattr(ledger, "_engine", boom)
    ledger.record(log())
    assert ledger.totals(None, None) == {"status": "unavailable", "rows": []}
    assert ledger.provider_amounts("cloudferro", WHEN) is None

    monkeypatch.setattr(ledger, "database_name", lambda: None)
    ledger.record(log())
    assert ledger.totals(None, None) == {"status": "off", "rows": []}


def test_invalid_database_name_is_rejected():
    with pytest.raises(ValueError):
        ledger.init('lenie"; DROP DATABASE x; --')
