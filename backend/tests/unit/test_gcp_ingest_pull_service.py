"""The GCP source of the cloud bridge; the shared import rules are covered by the AWS bridge tests."""

import base64
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library.gcp_ingest_pull_service import CREDENTIALS_KEY, GcpIngestPullService

KEY = base64.b64encode(json.dumps({"project_id": "proj"}).encode()).decode()


class Config:
    def __init__(self, **values):
        self.values = values

    def get(self, key):
        return self.values.get(key)

    def require(self, key):
        return self.values[key]


class Tracker:
    names = []

    def __init__(self, name, *_args):
        type(self).names.append(name)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def set_dates(self, **_kwargs):
        pass

    def set_counts(self, **_kwargs):
        pass

    def mark_partial(self, _note):
        pass


def response(status=200, payload=None, content=b""):
    reply = MagicMock(status_code=status, content=content)
    reply.json.return_value = payload
    return reply


def row(**fields):
    typed = {bool: "booleanValue", str: "stringValue", int: "integerValue"}
    return {"document": {"fields": {key: {typed[type(value)]: value} for key, value in fields.items()}}}


def service(http, *, key=KEY, watermark=None):
    database = MagicMock()
    database.scalar.side_effect = [watermark, None, None]
    config = Config(**({CREDENTIALS_KEY: key} if key else {}))
    return GcpIngestPullService(database, MagicMock(), config, http=http,
                                now=lambda: datetime(2026, 12, 24, 12, tzinfo=timezone.utc))


def test_unconfigured_job_does_nothing():
    http = MagicMock()

    assert service(http, key=None).run() == {"configured": False}
    assert http.mock_calls == []


def test_first_run_takes_the_whole_buffer_and_imports_with_content(monkeypatch):
    Tracker.names.clear()
    monkeypatch.setattr("library.legacy_aws_pull_service.ImportLogTracker", Tracker)
    ingest = MagicMock()
    ingest.return_value.ingest.return_value.status = "added"
    monkeypatch.setattr("library.legacy_aws_pull_service.DocumentIngestService", ingest)
    http = MagicMock()
    http.post.return_value = response(payload=[
        row(url="https://example.com/a", type="webpage", s3_uuid="u-1", created_at="2026-12-24T10:00:00.5",
            paywall=False),
        {"readTime": "2026-12-24T12:00:00Z"},
    ])
    http.get.side_effect = [response(content="zażółć".encode()), response(status=404)]

    result = service(http).run()

    assert (result["found"], result["added"], result["errors"]) == (1, 1, 0)
    assert Tracker.names == ["gcp_ingest_pull"]
    query = http.post.call_args.kwargs["json"]["structuredQuery"]
    assert query["where"]["fieldFilter"]["value"] == {"stringValue": "2025-12-31T23:55:00"}
    assert "/projects/proj/databases/ingest/" in http.post.call_args.args[0]
    assert "/b/proj-ingest-content/o/u-1.txt?alt=media" in http.get.call_args_list[0].args[0]
    request = ingest.return_value.ingest.call_args.args[0]
    assert (request.text, request.html, request.external_uuid) == ("zażółć", "", "u-1")


def test_next_run_starts_at_the_watermark_minus_overlap(monkeypatch):
    monkeypatch.setattr("library.legacy_aws_pull_service.ImportLogTracker", Tracker)
    http = MagicMock()
    http.post.return_value = response(payload=[{"readTime": "x"}])
    instance = service(http, watermark=datetime(2026, 12, 24, 4, tzinfo=timezone.utc))
    instance.config.values["GCP_INGEST_PULL_OVERLAP_SECONDS"] = "60"

    result = instance.run()

    assert result["query_since"] == "2026-12-24T03:59:00+00:00"
    assert result["found"] == 0
    http.get.assert_not_called()


def test_storage_error_is_not_mistaken_for_missing_content():
    http = MagicMock()
    failure = response(status=403)
    failure.raise_for_status.side_effect = RuntimeError("403")
    http.get.return_value = failure

    with pytest.raises(RuntimeError):
        service(http)._item_sources("u-1")


def test_broken_key_does_not_leak_into_the_error():
    with pytest.raises(ValueError) as error:
        service(MagicMock(), key="c2VjcmV0LXZhbHVl").run()

    assert "c2Vj" not in str(error.value) and "secret" not in str(error.value)
