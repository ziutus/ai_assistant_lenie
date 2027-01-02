"""Bind a source relationship proposal to its chunk and exact model result."""

import json

from itsdangerous import BadSignature

from library.prompt_templates import is_prompt_label
from library.spellcheck_provenance import _signer

TASK = "source_relationship_analysis"
FIELDS = ("subject", "predicate", "object", "evidence_excerpt", "confidence")


def _message(chunk_id, relation, label):
    return json.dumps([chunk_id, label, *(relation.get(key) for key in FIELDS)]).encode("ascii")


def sign_proposals(session, chunk_id, relations):
    versioned = [relation for relation in relations if relation.get("prompt_version")]
    signer = _signer(session, salt="source-relationship-proposal") if versioned else None
    if signer:
        for relation in versioned:
            label = relation["prompt_version"]
            signature = signer.get_signature(_message(chunk_id, relation, label)).decode("ascii")
            relation["proposal_token"] = f"{label}.{signature}"


def applied_version(session, chunk_id, relation):
    label = relation.get("prompt_version")
    token = relation.get("proposal_token")
    if not is_prompt_label(TASK, label) or not isinstance(token, str) or len(token) > 160 or not token.isascii():
        return None
    token_label, separator, signature = token.partition(".")
    if not separator or token_label != label:
        return None
    signer = _signer(session, salt="source-relationship-proposal")
    if signer:
        try:
            signer.unsign(_message(chunk_id, relation, label) + b"." + signature.encode("ascii"))
        except BadSignature:
            return None
        return label
    return None
