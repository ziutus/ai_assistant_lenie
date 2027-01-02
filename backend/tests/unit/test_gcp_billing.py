from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from flask import Flask, g

from library import gcp_billing

TABLE = "my-project.cloud_billing.gcp_billing_export_v1_X"
FIELDS = ("month", "currency", "project", "service", "sku", "cost_type", "cost", "credits", "last_export")


@pytest.fixture(autouse=True)
def _no_cache():
    gcp_billing.clear_cache()
    yield
    gcp_billing.clear_cache()


def _http(rows, **extra):
    http = MagicMock()
    http.post.return_value.json.return_value = {
        "jobComplete": True,
        "schema": {"fields": [{"name": name} for name in FIELDS]},
        "rows": [{"f": [{"v": value} for value in row]} for row in rows],
        **extra,
    }
    return http


def test_sums_credits_and_rows_without_a_project_for_the_chosen_month():
    http = _http([
        ("202612", "PLN", "lenie", "Compute Engine", "E2 core", "regular", "3.5", "-0.5", "1798800000"),
        ("202612", "PLN", "", "Pozostałe", "Pozostałe", "tax", "0.85", "0", "1798700000"),
        ("202611", "PLN", "lenie", "Cloud DNS", "Zone", "regular", "1.0", "0", "1798000000"),
    ])

    report = gcp_billing.report("202612", "key", TABLE, http=http)

    assert report["status"] == "ok"
    assert report["currencies"] == [{"currency": "PLN", "cost": "4.35", "credits": "-0.5", "total": "3.85"}]
    assert [row["service"] for row in report["rows"]] == ["Compute Engine", "Pozostałe"]
    assert report["months"] == ["202612", "202611"]
    assert [item["total"] for item in report["history"]] == ["3.85", "1.0"]
    assert report["last_export"].startswith("2027-01-01")
    request = http.post.call_args.kwargs["json"]
    assert request["maximumBytesBilled"] == str(gcp_billing.MAX_BYTES_BILLED)
    assert request["location"] == "EU"


def test_a_month_without_data_has_no_sum_and_the_query_is_cached():
    http = _http([])

    first = gcp_billing.report("202612", "key", TABLE, http=http)
    gcp_billing.report("202611", "key", TABLE, http=http)

    assert first["status"] == "ok"
    assert first["currencies"] == []
    assert http.post.call_count == 1


@pytest.mark.parametrize("key,table", [(None, TABLE), ("key", None)])
def test_without_configuration(key, table):
    assert gcp_billing.report("202612", key, table)["status"] == "not_configured"


@pytest.mark.parametrize("extra", [{"jobComplete": False}, {"pageToken": "next"}])
def test_a_partial_result_is_unavailable_not_a_lower_sum(extra):
    http = _http([("202612", "PLN", "p", "s", "k", "regular", "1", "0", "1798800000")], **extra)

    assert gcp_billing.report("202612", "key", TABLE, http=http)["status"] == "unavailable"


def test_a_table_name_that_is_not_a_table_path_is_never_queried():
    http = _http([])

    assert gcp_billing.report("202612", "key", "x` WHERE 1=1 --", http=http)["status"] == "unavailable"
    http.post.assert_not_called()


def test_shift_month_crosses_years():
    assert gcp_billing.shift_month("202701", -1) == "202612"
    assert gcp_billing.shift_month("202612", 1) == "202701"


def _get(monkeypatch, kind, query=""):
    from library.cloud_cost_routes import gcp_costs

    monkeypatch.setattr("library.cloud_cost_routes.load_config", lambda: SimpleNamespace(get=lambda name: None))
    with Flask(__name__).test_request_context(f"/cloud_costs/gcp{query}"):
        g.auth = SimpleNamespace(kind=kind)
        return gcp_costs()


def test_route_passes_the_month(monkeypatch):
    assert _get(monkeypatch, "user", "?month=2026-12").json["month"] == "202612"


def test_route_rejects_a_bad_month(monkeypatch):
    assert _get(monkeypatch, "user", "?month=2026-13")[1] == 400


def test_route_refuses_a_read_only_key(monkeypatch):
    from werkzeug.exceptions import Forbidden

    with pytest.raises(Forbidden):
        _get(monkeypatch, "read_only")
