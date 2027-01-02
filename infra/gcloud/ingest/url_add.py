"""url_add: cloud ingest buffer (ADR-042), the Cloud Run port of the AWS url-add Lambda.

The request body and the stored item keys match the Lambda, so the NAS bridge reads both the same way.
Page text and HTML go to Cloud Storage, metadata to Firestore.
"""

import functools
import logging
import os
import uuid
from datetime import datetime, timezone

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

COLLECTION = "documents"
OPERATIONS = {"create", "refresh", "fill_missing_html"}
TYPES_WITH_CONTENT = {"webpage", "social_media_post"}
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "OPTIONS,POST,GET",
    "Access-Control-Allow-Headers": "content-type,x-api-key",
}


class InvalidRequest(ValueError):
    """The message is returned to the client."""


@functools.cache
def _bucket():
    from google.cloud import storage

    return storage.Client().bucket(os.environ["BUCKET_NAME"])


@functools.cache
def _database():
    from google.cloud import firestore

    return firestore.Client(database=os.environ["FIRESTORE_DATABASE"])


def _reply(body, status=200):
    return body, status, CORS_HEADERS


def _build_item(data):
    """Validate the request and return (item, text, html); text is empty when nothing has to be stored."""
    if not isinstance(data, dict):
        raise InvalidRequest("Request body must be a JSON object")

    url = data.get("url")
    url_type = data.get("type")
    if not (isinstance(url, str) and url and isinstance(url_type, str) and url_type):
        raise InvalidRequest("Missing required parameter(s): 'url' or 'type'")

    text = data.get("text") or ""
    html = data.get("html") or ""
    if not (isinstance(text, str) and isinstance(html, str)):
        raise InvalidRequest("'text' and 'html' must be strings")

    operation = data.get("operation", "create")
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise InvalidRequest("Invalid operation")
    target_document_id = None
    if operation == "refresh":
        try:
            target_document_id = int(data.get("target_document_id"))
        except (TypeError, ValueError):
            raise InvalidRequest("Refresh requires target_document_id") from None
        if target_document_id <= 0 or url_type != "webpage" or not html:
            raise InvalidRequest("Refresh requires a webpage with HTML")
    if operation == "fill_missing_html" and (url_type != "webpage" or not html):
        raise InvalidRequest("Filling source requires a webpage with HTML")

    requires_login = data.get("requires_login")
    if requires_login is None:
        requires_login = url_type == "social_media_post"
    else:
        requires_login = requires_login in (True, "true", "True", 1, "1")

    document_id = str(uuid.uuid4())
    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    item = {
        "document_id": document_id,
        "url": url,
        "type": url_type,
        "source": data.get("source", "own"),
        "note": data.get("note", "default_note"),
        "title": data.get("title", ""),
        "language": data.get("language", ""),
        "paywall": data.get("paywall", False),
        "requires_login": requires_login,
        "chapter_list": data.get("chapter_list", False),
        "created_at": timestamp,
        "created_date": timestamp[:10],
        "operation": operation,
    }
    for key in ("social_platform", "byline", "original_id", "published_on"):
        if data.get(key):
            item[key] = data[key]
    if target_document_id:
        item["target_document_id"] = target_document_id

    if url_type not in TYPES_WITH_CONTENT or not text:
        return item, "", ""
    item["s3_uuid"] = document_id  # the Lambda's name, which the NAS bridge reads
    return item, text, html


def _store(item, text, html):
    document_id = item["document_id"]
    # Content first: an entry in Firestore must never point at a missing file.
    for suffix, content, content_type in (("txt", text, "text/plain"), ("html", html, "text/html")):
        if content:
            _bucket().blob(f"{document_id}.{suffix}").upload_from_string(
                content, content_type=f"{content_type}; charset=utf-8", if_generation_match=0
            )
    _database().collection(COLLECTION).document(document_id).create(item)


def url_add(request):
    """HTTP entry point. Authentication is the job of the API Gateway in front of it."""
    if request.method == "OPTIONS":
        return _reply("")
    if request.method != "POST":
        return _reply({"message": "Method not allowed"}, 405)

    try:
        item, text, html = _build_item(request.get_json(force=True, silent=True))
    except InvalidRequest as error:
        return _reply({"message": str(error)}, 400)

    try:
        _store(item, text, html)
    except Exception:
        logger.exception("Failed to store submission %s", item["document_id"])
        return _reply({"message": "Failed to store the submission"}, 500)

    logger.info("Stored submission %s (%s)", item["document_id"], item["type"])
    return _reply(
        {
            "status": "queued",
            "message": "Document submission queued for import",
            "document_id": item["document_id"],
            "submission_id": item["document_id"],
        }
    )
