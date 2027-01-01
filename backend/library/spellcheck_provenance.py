"""Verify that a separate review request applies the exact model proposal."""

import json

from itsdangerous import BadSignature, Signer

from library.app_settings import get_setting

_SIGNING_KEY = "transcript_spellcheck_proposal_signing_key"


def _signer(session, salt="transcript-spellcheck-proposal"):
    key = get_setting(session, _SIGNING_KEY)
    return Signer(key, salt=salt) if isinstance(key, str) and key else None


def _message(document_id, original, replacement, label) -> bytes:
    return json.dumps([document_id, original, replacement, label]).encode("ascii")


def sign_proposals(session, document_id, proposals) -> None:
    versioned = [p for p in proposals if p and p.get("prompt_version") and p.get("replacement")]
    signer = _signer(session) if versioned else None
    if signer:
        for item in versioned:
            label = item["prompt_version"]
            signature = signer.get_signature(_message(document_id, item["original"], item["replacement"], label))
            item["proposal_token"] = f"{label}.{signature.decode('ascii')}"


def applied_version(session, document_id, original, replacement, token) -> str | None:
    if not isinstance(token, str) or len(token) > 160 or not token.isascii():
        return None
    label, separator, signature = token.partition(".")
    if not separator or not label or len(label) > 64:
        return None
    signer = _signer(session)
    if signer:
        message = _message(document_id, original, replacement, label)
        try:
            signer.unsign(message + b"." + signature.encode("ascii"))
        except BadSignature:
            return None
        return label
    return None
