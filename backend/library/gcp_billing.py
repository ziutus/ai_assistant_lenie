"""Google Cloud costs, read from the Cloud Billing export in BigQuery.

The calculation follows docs/deployment/gcloud-cost-monitoring.md: invoice month, every row of the billing
account (also without a project), credits added to cost. One query aggregates the recent months and its result
is cached, so reloading the page does not start a series of queries.
"""

from __future__ import annotations

import datetime
import logging
import re
import threading
import time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from library.gcp_ingest_pull_service import _service_account_info

logger = logging.getLogger(__name__)

CREDENTIALS_KEY = "GCP_BILLING_SERVICE_ACCOUNT_KEY"
TABLE_KEY = "GCP_BILLING_TABLE"
SCOPES = ("https://www.googleapis.com/auth/bigquery",)
LOCATION = "EU"
TIMEOUT_SECONDS = 30
MAX_BYTES_BILLED = 1_000_000_000
CACHE_SECONDS = 600
HISTORY_MONTHS = 13
_TABLE_PATTERN = re.compile(r"([a-z][a-z0-9-]{4,28}[a-z0-9])\.([A-Za-z0-9_]+)\.([A-Za-z0-9_-]+)")
_TIMEZONE = ZoneInfo("Europe/Warsaw")

QUERY = """
SELECT
  invoice.month AS month,
  currency,
  COALESCE(project.id, '') AS project,
  COALESCE(service.description, 'Pozostałe') AS service,
  COALESCE(sku.description, 'Pozostałe') AS sku,
  cost_type,
  SUM(CAST(cost AS NUMERIC)) AS cost,
  SUM(IFNULL((SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) AS c), 0)) AS credits,
  UNIX_SECONDS(MAX(export_time)) AS last_export
FROM `{table}`
WHERE invoice.month >= @since
GROUP BY 1, 2, 3, 4, 5, 6
"""

_cache: dict[str, tuple[float, list[dict]]] = {}
_lock = threading.Lock()


class GcpBillingError(RuntimeError):
    pass


def shift_month(month: str, by: int) -> str:
    """``"202701"`` shifted by a number of months."""
    index = int(month[:4]) * 12 + int(month[4:]) - 1 + by
    return f"{index // 12:04d}{index % 12 + 1:02d}"


def current_month() -> str:
    return datetime.datetime.now(_TIMEZONE).strftime("%Y%m")


def _session(raw_key: str):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    info = _service_account_info(raw_key, CREDENTIALS_KEY)
    return AuthorizedSession(service_account.Credentials.from_service_account_info(info, scopes=SCOPES))


def _query(table: str, since: str, http: Any) -> list[dict]:
    match = _TABLE_PATTERN.fullmatch(table)
    if not match:
        raise GcpBillingError(f"{TABLE_KEY} must be project.dataset.table")
    response = http.post(
        f"https://bigquery.googleapis.com/bigquery/v2/projects/{match.group(1)}/queries",
        json={
            "query": QUERY.format(table=table),
            "useLegacySql": False,
            "location": LOCATION,
            "maximumBytesBilled": str(MAX_BYTES_BILLED),
            "timeoutMs": (TIMEOUT_SECONDS - 5) * 1000,
            "parameterMode": "NAMED",
            "queryParameters": [{"name": "since", "parameterType": {"type": "STRING"},
                                 "parameterValue": {"value": since}}],
        },
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    body = response.json()
    # A partial result would show a too low sum, so it is an error.
    if not body.get("jobComplete") or body.get("pageToken"):
        raise GcpBillingError("BigQuery did not return the whole result")
    names = [field["name"] for field in body["schema"]["fields"]]
    return [dict(zip(names, (cell["v"] for cell in row["f"]))) for row in body.get("rows", [])]


def _rows(table: str, raw_key: str, http: Any) -> list[dict]:
    with _lock:
        cached = _cache.get(table)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        rows = _query(table, shift_month(current_month(), 1 - HISTORY_MONTHS), http or _session(raw_key))
        _cache[table] = (time.monotonic() + CACHE_SECONDS, rows)
        return rows


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _amounts(cost: Decimal, credits: Decimal) -> dict:
    return {"cost": format(cost, "f"), "credits": format(credits, "f"), "total": format(cost + credits, "f")}


def _sums(rows: list[dict], key: tuple[str, ...]) -> dict[tuple, list[Decimal]]:
    sums: dict[tuple, list[Decimal]] = {}
    for row in rows:
        amounts = sums.setdefault(tuple(row[name] for name in key), [Decimal(0), Decimal(0)])
        amounts[0] += Decimal(row["cost"] or 0)
        amounts[1] += Decimal(row["credits"] or 0)
    return sums


def report(month: str, raw_key: str | None, table: str | None, http: Any = None) -> dict:
    """One invoice month. ``status`` is ``ok``, ``not_configured`` or ``unavailable``; ``ok`` with no rows means
    the export holds nothing for that month, which is not the same as a cost of zero."""
    result = {"status": "ok", "month": month, "months": [], "last_export": None,
              "currencies": [], "rows": [], "history": []}
    if not raw_key or not table:
        return {**result, "status": "not_configured"}
    try:
        rows = _rows(table.strip(), raw_key, http)
    except Exception:  # noqa: BLE001 - credentials and query details must not reach the browser
        logger.warning("Google Cloud billing export could not be read", exc_info=True)
        return {**result, "status": "unavailable"}

    selected = [row for row in rows if row["month"] == month]
    exports = [int(float(row["last_export"])) for row in rows if row["last_export"] is not None]
    if exports:
        result["last_export"] = datetime.datetime.fromtimestamp(max(exports), datetime.timezone.utc).isoformat()
    result["months"] = sorted({row["month"] for row in rows}, reverse=True)
    result["history"] = [
        {"month": key[0], "currency": key[1], **_amounts(*amounts)}
        for key, amounts in sorted(_sums(rows, ("month", "currency")).items(), reverse=True)
    ]
    result["currencies"] = [
        {"currency": key[0], **_amounts(*amounts)}
        for key, amounts in sorted(_sums(selected, ("currency",)).items())
    ]
    result["rows"] = [
        {"project": key[0], "service": key[1], "sku": key[2], "cost_type": key[3], "currency": key[4],
         **_amounts(*amounts)}
        for key, amounts in sorted(
            _sums(selected, ("project", "service", "sku", "cost_type", "currency")).items(),
            key=lambda item: (-(item[1][0] + item[1][1]), item[0]),
        )
    ]
    return result
