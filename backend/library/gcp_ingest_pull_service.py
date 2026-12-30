"""NAS-side pull from the Google Cloud ingest buffer (ADR-042).

Same import rules as the legacy AWS bridge; only the source differs. Firestore and Cloud Storage
are read over REST with a read-only service account, so no extra client libraries are needed.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from library.legacy_aws_pull_service import LegacyAwsPullService


CREDENTIALS_KEY = "GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY"
# Fixed by infra/gcloud/ingest.
DATABASE = "ingest"
COLLECTION = "documents"
BUCKET_SUFFIX = "-ingest-content"
SCOPES = (
    "https://www.googleapis.com/auth/datastore",
    "https://www.googleapis.com/auth/devstorage.read_only",
)
TIMEOUT_SECONDS = 60
# The buffer is new and keeps content for a limited time, so a first run takes everything.
FIRST_SINCE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _value(field: dict[str, Any]) -> Any:
    """Decode one Firestore REST value; the function writes only JSON types."""
    kind, value = next(iter(field.items()))
    if kind == "integerValue":
        return int(value)
    if kind == "nullValue":
        return None
    if kind == "arrayValue":
        return [_value(item) for item in value.get("values", [])]
    if kind == "mapValue":
        return {key: _value(item) for key, item in value.get("fields", {}).items()}
    return value


def _service_account_info(raw: str, key: str = CREDENTIALS_KEY) -> dict[str, Any]:
    """Accept the key file as JSON or as base64 of it (one line, safe for env files)."""
    try:
        text = raw.strip()
        if not text.startswith("{"):
            text = base64.b64decode(text).decode("utf-8")
        info = json.loads(text)
        info["project_id"]
    except (ValueError, KeyError, TypeError):
        # Never let the parser's message carry parts of the key into job results.
        raise ValueError(f"{key} is not a service account key") from None
    return info


@dataclass
class GcpIngestPullService(LegacyAwsPullService):
    http: Any | None = None

    job_name = "gcp_ingest_pull"
    source_label = "GCP ingest"
    overlap_key = "GCP_INGEST_PULL_OVERLAP_SECONDS"

    def run(self, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
        # A scheduled task with no key configured is not a failure.
        if not self.config.get(CREDENTIALS_KEY):
            return {"configured": False}
        return super().run(parameters)

    def _first_since(self) -> datetime:
        return FIRST_SINCE

    def _connect(self):
        info = _service_account_info(self.config.require(CREDENTIALS_KEY))
        if self.http is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account

            credentials = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
            self.http = AuthorizedSession(credentials)
        return info["project_id"]

    def _list_items(self, since: datetime, until: datetime) -> list[dict]:
        project = self._connect()
        url = (f"https://firestore.googleapis.com/v1/projects/{project}/databases/{DATABASE}"
               "/documents:runQuery")
        # created_at is stored as a naive UTC ISO string, so string order is time order.
        query = {
            "from": [{"collectionId": COLLECTION}],
            "where": {"fieldFilter": {
                "field": {"fieldPath": "created_at"},
                "op": "GREATER_THAN_OR_EQUAL",
                "value": {"stringValue": since.astimezone(timezone.utc).replace(tzinfo=None).isoformat()},
            }},
            "orderBy": [{"field": {"fieldPath": "created_at"}, "direction": "ASCENDING"}],
        }
        response = self.http.post(url, json={"structuredQuery": query}, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        return [
            {key: _value(field) for key, field in row["document"].get("fields", {}).items()}
            for row in response.json()
            if "document" in row
        ]

    def _item_sources(self, external_uuid: str) -> tuple[str, str]:
        project = self._connect()
        values = {}
        for extension in ("txt", "html"):
            name = quote(f"{external_uuid}.{extension}", safe="")
            response = self.http.get(
                f"https://storage.googleapis.com/storage/v1/b/{project}{BUCKET_SUFFIX}/o/{name}?alt=media",
                timeout=TIMEOUT_SECONDS,
            )
            if response.status_code == 404:
                continue
            response.raise_for_status()
            values[extension] = response.content.decode("utf-8")
        return values.get("txt", ""), values.get("html", "")
