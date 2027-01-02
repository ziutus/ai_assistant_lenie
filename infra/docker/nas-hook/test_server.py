import json

import pytest
from server import MAX_PENDING, handle_request, sign

SECRET = "s" * 40
COMMIT = "a" * 40
NOW = 1_800_000_000


def send(tmp_path, body, *, secret=SECRET, timestamp=str(NOW), signature=None):
    signature = sign(secret, timestamp, body) if signature is None else signature
    return handle_request(SECRET, tmp_path, timestamp, signature, body, NOW)


def body(commit=COMMIT):
    return json.dumps({"commit": commit}).encode()


def test_valid_request_is_queued(tmp_path):
    assert send(tmp_path, body()) == 202
    assert [p.name for p in tmp_path.iterdir()] == [COMMIT]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"secret": "x" * 40},
        {"signature": ""},
        {"signature": "zażółć"},
        {"timestamp": str(NOW - 301)},
        {"timestamp": str(NOW + 301)},
        {"timestamp": "abc"},
    ],
)
def test_bad_signature_or_time_is_rejected(tmp_path, kwargs):
    assert send(tmp_path, body(), **kwargs) == 401
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("payload", [b"not json", b"[]", b"{}", body("../etc/passwd"), body("A" * 40), body(5)])
def test_only_a_commit_sha_is_accepted(tmp_path, payload):
    assert send(tmp_path, payload) == 400
    assert not list(tmp_path.iterdir())


def test_queue_is_bounded(tmp_path):
    for number in range(MAX_PENDING):
        (tmp_path / f"{number:040x}").touch()
    assert send(tmp_path, body()) == 429
    assert send(tmp_path, body(f"{0:040x}")) == 202
