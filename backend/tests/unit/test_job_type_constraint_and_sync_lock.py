"""Regressions from the NAS worker outage of 2026-12-14."""

import importlib.util
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library import whatsapp_sync_service as svc
from library.db.models import Job
from library.job_queue import JOB_TYPES

MIGRATION = Path(__file__).parents[2] / "alembic" / "versions" / "d3b8f1a6c92e_channel_auto_analysis_job_type.py"


def _quoted(sql: str) -> set[str]:
    return set(re.findall(r"'([a-z_]+)'", sql))


def test_every_job_type_is_allowed_by_model_and_migration():
    model_sql = next(str(c.sqltext) for c in Job.__table__.constraints if c.name == "ck_jobs_type")
    spec = importlib.util.spec_from_file_location("job_type_migration", MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert _quoted(model_sql) == JOB_TYPES
    assert _quoted(migration._AFTER) == JOB_TYPES


@pytest.mark.parametrize("locked", [True, False])
def test_cycle_lock_is_taken_and_released_on_one_dedicated_connection(locked):
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "postgresql"
    connection = session.get_bind.return_value.connect.return_value.__enter__.return_value
    connection.execute.return_value.scalar.return_value = locked

    with pytest.raises(RuntimeError), svc._cycle_lock(session) as got:
        assert got is locked
        session.commit()  # must not matter which connection the session uses next
        raise RuntimeError("cycle failed")

    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert ("pg_advisory_unlock" in statements[-1]) is locked
    session.execute.assert_not_called()
