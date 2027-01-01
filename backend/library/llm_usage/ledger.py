"""Shared cost ledger of every Lenie instance (docs/adr/adr-043-nas-test-slots.md, "Cost ledger").

``llm_usage_logs`` stays in each instance's own database. On top of it every call adds a short row - no content,
no titles, no document ids - to a separate database (``LLM_LEDGER_DATABASE``, ``lenie-costs``) on the same
PostgreSQL server, so the total includes test slots whose database is later dropped. Without that setting the
ledger is off. A ledger that cannot be reached never fails a model call: the local row remains and
``backfill`` fills the gap.

Command line (in the backend container use ``/app/.venv/bin/python``)::

    python -m library.llm_usage.ledger init
    python -m library.llm_usage.ledger backfill --environment prod          # dry run
    python -m library.llm_usage.ledger backfill --environment prod --apply
"""

from __future__ import annotations

import argparse
import datetime
import logging
import os
import re
import uuid

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.engine import URL

from library import deploy_slot
from library.config_loader import load_config

logger = logging.getLogger(__name__)

DEFAULT_DATABASE = "lenie-costs"
TIMEOUT_SECONDS = 3
BATCH_SIZE = 1000

metadata = MetaData()
entries = Table(
    "llm_cost_entries", metadata,
    Column("uid", String(36), primary_key=True),
    Column("called_at", DateTime, nullable=False, index=True),  # naive UTC, as in llm_usage_logs
    Column("environment", String(20), nullable=False),
    Column("branch", String(200)),
    Column("provider", String(50), nullable=False),
    Column("model", String(100), nullable=False),
    Column("operation", String(50), nullable=False),
    Column("prompt_tokens", Integer),
    Column("completion_tokens", Integer),
    Column("total_tokens", Integer),
    Column("cost_amount", Numeric(18, 10)),
    Column("cost_currency", String(3)),
    Column("cost_status", String(20), nullable=False),
    Column("success", Boolean, nullable=False),
)

_engines: dict = {}


def database_name() -> str | None:
    """The ledger database, or None when the ledger is off."""
    return (load_config().get("LLM_LEDGER_DATABASE") or "").strip() or None


def environment() -> str:
    slot = deploy_slot.slot_id()
    if slot is not None:
        return f"slot{slot}"
    return os.environ.get("LLM_LEDGER_ENVIRONMENT", "").strip() or "dev"


def _url(database: str) -> URL:
    cfg = load_config()
    port = cfg.get("POSTGRESQL_PORT")
    return URL.create(
        drivername="postgresql+psycopg2",
        username=cfg.require("POSTGRESQL_USER"),
        password=cfg.require("POSTGRESQL_PASSWORD"),
        host=cfg.require("POSTGRESQL_HOST"),
        port=int(port) if port is not None else None,
        database=database,
    )


def _engine(database: str):
    if database not in _engines:
        connect_args = {"connect_timeout": TIMEOUT_SECONDS,
                        "options": f"-c statement_timeout={TIMEOUT_SECONDS * 1000}"}
        sslmode = load_config().get("POSTGRESQL_SSLMODE")
        if sslmode:
            connect_args["sslmode"] = sslmode
        _engines[database] = create_engine(_url(database), pool_pre_ping=True, pool_size=2,
                                           connect_args=connect_args)
    return _engines[database]


def entry(log, environment_name: str, branch: str | None) -> dict:
    """The ledger row of one ``LlmUsageLog``.

    ``uid`` is derived from the local row, so the writer and ``backfill`` give the same call the same id.
    """
    key = f"{log.id}|{log.called_at.isoformat()}|{log.provider}|{log.model}"
    return {
        "uid": str(uuid.uuid5(uuid.NAMESPACE_URL, f"lenie-llm-usage|{key}")),
        "called_at": log.called_at,
        "environment": environment_name,
        "branch": branch,
        "provider": log.provider,
        "model": log.model,
        "operation": log.operation,
        "prompt_tokens": log.prompt_tokens,
        "completion_tokens": log.completion_tokens,
        "total_tokens": log.total_tokens,
        "cost_amount": log.cost_amount,
        "cost_currency": log.cost_currency,
        "cost_status": log.cost_status,
        "success": log.success,
    }


def upsert(engine, rows: list[dict]) -> None:
    """Insert rows; a row already there only gets the newer price (environment and branch stay)."""
    if engine.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        from sqlalchemy.dialects.postgresql import insert
    statement = insert(entries)
    statement = statement.on_conflict_do_update(index_elements=[entries.c.uid], set_={
        name: statement.excluded[name] for name in ("cost_amount", "cost_currency", "cost_status")
    })
    with engine.begin() as connection:
        connection.execute(statement, rows)


def record(log) -> None:
    """Add one committed usage row to the ledger. Never raises."""
    try:
        database = database_name()
        if database is None:
            return
        upsert(_engine(database), [entry(log, environment(), os.environ.get("LENIE_BRANCH", "").strip() or None)])
    except (SystemExit, Exception):
        logger.warning("Cost ledger write failed; the local llm_usage_logs row remains", exc_info=True)


def _read(statement) -> dict:
    database = database_name()
    if database is None:
        return {"status": "off", "rows": []}
    try:
        with _engine(database).connect() as connection:
            return {"status": "ok", "rows": connection.execute(statement).all()}
    except (SystemExit, Exception):
        logger.warning("Cost ledger read failed", exc_info=True)
        return {"status": "unavailable", "rows": []}


def totals(start: datetime.datetime | None, end: datetime.datetime | None) -> dict:
    """``{"status": off|unavailable|ok, "rows": [...]}`` per environment and currency, ``end`` exclusive."""
    c = entries.c
    statement = select(
        c.environment, c.cost_currency, func.count().label("calls"),
        func.coalesce(func.sum(c.total_tokens), 0).label("tokens"), func.sum(c.cost_amount).label("cost"),
        func.count().filter(c.cost_status == "unknown").label("unknown_calls"),
    ).group_by(c.environment, c.cost_currency).order_by(c.environment, c.cost_currency)
    if start is not None:
        statement = statement.where(c.called_at >= start)
    if end is not None:
        statement = statement.where(c.called_at < end)
    result = _read(statement)
    return {"status": result["status"], "rows": [
        {"environment": r.environment, "currency": r.cost_currency, "calls": r.calls, "tokens": r.tokens,
         "cost": None if r.cost is None else str(r.cost), "unknown_calls": r.unknown_calls}
        for r in result["rows"]
    ]}


def provider_amounts(provider: str, since: datetime.datetime) -> list | None:
    """``(currency, sum)`` of one provider in every environment; None when the ledger cannot answer."""
    c = entries.c
    result = _read(select(c.cost_currency, func.sum(c.cost_amount))
                   .where(c.provider == provider, c.called_at >= since).group_by(c.cost_currency))
    return result["rows"] if result["status"] == "ok" else None


def init(database: str) -> None:
    """Create the ledger database (if missing) and its table."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", database):
        raise ValueError(f"invalid database name: {database!r}")
    server = create_engine(_url("postgres"), isolation_level="AUTOCOMMIT")
    try:
        with server.connect() as connection:
            exists = connection.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"),
                                        {"name": database}).first()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{database}"'))
    finally:
        server.dispose()
    metadata.create_all(_engine(database))


def backfill(session, engine, environment_name: str, apply: bool) -> int:
    """Copy this instance's ``llm_usage_logs`` into the ledger; returns the number of rows read."""
    from library.db.models import LlmUsageLog

    last_id, total = 0, 0
    while True:
        logs = session.scalars(
            select(LlmUsageLog).where(LlmUsageLog.id > last_id).order_by(LlmUsageLog.id).limit(BATCH_SIZE)
        ).all()
        if not logs:
            return total
        if apply:
            upsert(engine, [entry(log, environment_name, None) for log in logs])
        last_id, total = logs[-1].id, total + len(logs)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Lenie shared cost ledger")
    parser.add_argument("command", choices=("init", "backfill"))
    parser.add_argument("--database", default=DEFAULT_DATABASE)
    parser.add_argument("--environment", help="label of the copied rows, e.g. prod (backfill only)")
    parser.add_argument("--apply", action="store_true", help="write the rows (backfill is a dry run without it)")
    args = parser.parse_args(argv)
    if args.command == "init":
        init(args.database)
        print(f"Ledger ready in database {args.database}")
        return
    if not args.environment:
        parser.error("backfill needs --environment")
    from library.db.engine import get_session

    session = get_session()
    try:
        count = backfill(session, _engine(args.database) if args.apply else None, args.environment, args.apply)
    finally:
        session.close()
    print(f"{'Copied' if args.apply else 'Would copy'} {count} rows as {args.environment!r}")


if __name__ == "__main__":
    main()
