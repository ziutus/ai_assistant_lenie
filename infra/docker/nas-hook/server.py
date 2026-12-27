"""Receive "new images are ready" requests from GitHub Actions.

The only internet-facing part of the hook. It never talks to Docker: a valid,
signed request becomes an empty file named after the commit, and a cron job on
the NAS host (pull-images.sh) does the pulling. Standard library only.
"""

import hashlib
import hmac
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 1024
MAX_SKEW_S = 300
MAX_PENDING = 20
COMMIT_RE = re.compile(r"[0-9a-f]{40}")


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def handle_request(secret: str, requests_dir: Path, timestamp: str, signature: str, body: bytes, now: float) -> int:
    """Validate one request and queue it. Returns the HTTP status."""
    if not (timestamp.isascii() and timestamp.isdigit()) or abs(now - int(timestamp)) > MAX_SKEW_S:
        return 401
    if not hmac.compare_digest(sign(secret, timestamp, body).encode(), signature.encode("utf-8", "replace")):
        return 401
    try:
        commit = json.loads(body)["commit"]
    except (ValueError, KeyError, TypeError):
        return 400
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        return 400
    target = requests_dir / commit
    if not target.exists() and sum(1 for _ in requests_dir.iterdir()) >= MAX_PENDING:
        return 429
    target.touch()
    return 202


class Handler(BaseHTTPRequestHandler):
    secret = ""
    requests_dir = Path("/requests")
    timeout = 10

    def _reply(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self._reply(200 if self.path == "/healthz" else 404)

    def do_POST(self) -> None:
        if self.path != "/images":
            return self._reply(404)
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()) or not 0 < int(length) <= MAX_BODY:
            return self._reply(400)
        status = handle_request(
            self.secret,
            self.requests_dir,
            self.headers.get("X-Lenie-Timestamp", ""),
            self.headers.get("X-Lenie-Signature", ""),
            self.rfile.read(int(length)),
            time.time(),
        )
        self._reply(status)


def main() -> None:
    Handler.secret = os.environ.get("NAS_HOOK_SECRET", "")
    if len(Handler.secret) < 32:
        sys.exit("NAS_HOOK_SECRET must have at least 32 characters")
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()


if __name__ == "__main__":
    main()
