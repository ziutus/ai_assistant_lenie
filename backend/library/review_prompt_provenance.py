"""Bind prompt provenance to the exact values accepted by a reviewer."""

import json

from itsdangerous import BadSignature

from library.spellcheck_provenance import _signer


def _message(scope, field, value, label):
    return json.dumps([scope, field, value, label], sort_keys=True, default=str).encode("ascii")


def sign_fields(session, scope, fields, versions):
    if not any(versions.values()):
        return {}
    signer = _signer(session, salt="review-prompt-provenance")
    if not signer:
        return {}
    return {
        field: f"{label}.{signer.get_signature(_message(scope, field, value, label)).decode('ascii')}"
        for field, value in fields.items()
        if (label := versions.get(field))
    }


def accepted_versions(session, scope, fields, tokens):
    if not isinstance(tokens, dict) or not tokens:
        return {}
    signer = _signer(session, salt="review-prompt-provenance")
    if not signer:
        return {}
    versions = {}
    for field, value in fields.items():
        token = tokens.get(field)
        if not isinstance(token, str) or not token.isascii() or len(token) > 160:
            continue
        label, found, signature = token.partition(".")
        if not found or not label or len(label) > 64:
            continue
        try:
            signer.unsign(_message(scope, field, value, label) + b"." + signature.encode("ascii"))
        except BadSignature:
            continue
        versions[field] = label
    return versions


def remember(row, versions):
    if versions:
        row.review_prompt_versions = {**(row.review_prompt_versions or {}), **versions}
