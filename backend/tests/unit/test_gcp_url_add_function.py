"""The GCP url_add function (infra/gcloud/ingest/url_add.py), with fake Storage and Firestore."""

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from flask import Flask, request

SOURCE = Path(__file__).resolve().parents[3] / "infra" / "gcloud" / "ingest" / "url_add.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("gcp_url_add_main", SOURCE)
    module = importlib.util.module_from_spec(spec)
    # No __pycache__ in the Terraform directory: gcloud would upload it.
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


@pytest.fixture
def function(monkeypatch):
    module = _load_module()
    calls = MagicMock()  # one parent, so the order of writes can be checked
    monkeypatch.setattr(module, "_bucket", lambda: calls.bucket)
    monkeypatch.setattr(module, "_database", lambda: calls.database)
    module.calls = calls
    return module


def _call(function, body=None, method="POST"):
    with Flask(__name__).test_request_context("/url_add", method=method, json=body):
        return function.url_add(request)


def _stored_item(function):
    return function.calls.database.collection.return_value.document.return_value.create.call_args.args[0]


def test_webpage_is_stored_with_content_before_metadata(function):
    body, status, headers = _call(
        function, {"url": "https://example.com/a", "type": "webpage", "text": "tekst", "html": "<p>tekst</p>"}
    )

    assert status == 200
    assert body["status"] == "queued"
    assert body["submission_id"] == body["document_id"]
    assert headers["Access-Control-Allow-Origin"] == "*"

    item = _stored_item(function)
    assert item["document_id"] == item["s3_uuid"] == body["document_id"]
    assert item["created_date"] == item["created_at"][:10]
    assert "+" not in item["created_at"]  # naive UTC, as the Lambda writes it
    assert (item["source"], item["note"], item["operation"]) == ("own", "default_note", "create")
    assert item["requires_login"] is False
    assert "text" not in item and "html" not in item

    blobs = [c.args[0] for c in function.calls.bucket.blob.call_args_list]
    assert blobs == [f"{body['document_id']}.txt", f"{body['document_id']}.html"]
    function.calls.database.collection.assert_called_once_with("documents")
    names = [name for name, _, _ in function.calls.mock_calls]
    assert names.index("bucket.blob().upload_from_string") < names.index("database.collection().document().create")


def test_link_has_no_content_and_keeps_optional_fields(function):
    _, status, _ = _call(
        function,
        {"url": "https://example.com/b", "type": "link", "text": "ignored", "byline": "Autor", "published_on": ""},
    )

    assert status == 200
    function.calls.bucket.blob.assert_not_called()
    item = _stored_item(function)
    assert item["byline"] == "Autor"
    assert "s3_uuid" not in item and "published_on" not in item


@pytest.mark.parametrize(("raw", "expected"), [(None, True), ("false", False), ("true", True), (0, False)])
def test_requires_login_of_social_media_post(function, raw, expected):
    body = {"url": "https://example.com/p", "type": "social_media_post"}
    if raw is not None:
        body["requires_login"] = raw

    _call(function, body)

    assert _stored_item(function)["requires_login"] is expected


def test_refresh_keeps_target_document_id(function):
    _call(
        function,
        {
            "url": "https://example.com/c",
            "type": "webpage",
            "text": "t",
            "html": "<p>t</p>",
            "operation": "refresh",
            "target_document_id": "17",
        },
    )

    assert _stored_item(function)["target_document_id"] == 17


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {"url": "https://example.com"},
        {"type": "link"},
        {"url": "https://example.com", "type": "webpage", "text": 5},
        {"url": "https://example.com", "type": "link", "operation": "delete"},
        {"url": "https://example.com", "type": "webpage", "html": "<p/>", "operation": "refresh"},
        {
            "url": "https://example.com",
            "type": "webpage",
            "operation": "refresh",
            "target_document_id": 1,
        },
        {"url": "https://example.com", "type": "link", "html": "<p/>", "operation": "fill_missing_html"},
    ],
)
def test_invalid_request_writes_nothing(function, body):
    _, status, _ = _call(function, body)

    assert status == 400
    assert function.calls.mock_calls == []


def test_storage_failure_hides_details_and_skips_metadata(function):
    function.calls.bucket.blob.return_value.upload_from_string.side_effect = RuntimeError("secret detail")

    body, status, _ = _call(function, {"url": "https://example.com/d", "type": "webpage", "text": "t"})

    assert status == 500
    assert "secret" not in body["message"]
    function.calls.database.collection.assert_not_called()


@pytest.mark.parametrize(("method", "expected"), [("OPTIONS", 200), ("GET", 405)])
def test_other_methods(function, method, expected):
    _, status, headers = _call(function, method=method)

    assert status == expected
    assert "x-api-key" in headers["Access-Control-Allow-Headers"]
    assert function.calls.mock_calls == []
