"""Document-local organization prefixes, merged only after contextual LLM confirmation.

Single-word heads are out of scope. No registry aliases are written (doc #11278).
The caller's document_usage_context covers ai_ask, just as for generic_geo_heads.
"""

from __future__ import annotations

import json
import logging
import re

from unidecode import unidecode

from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.llm_parallel import map_llm_calls

TASK = "ner_org_short_name_verification"
logger = logging.getLogger(__name__)
MAX_CANDIDATES = 12
# A normal answer takes under 200 tokens. The model sometimes repeats itself inside "rationale" until the
# limit (doc #11287); such a cut answer is no verdict, even when its "choice" is readable (it was wrong there).
MAX_RESPONSE_TOKENS = 400
MAX_SNIPPETS = 3
SNIPPET_WINDOW = 200



def _model() -> str:
    return load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL


def _words(name: str) -> list[str]:
    return unidecode(name).casefold().split()


def _compatible(left: str, right: str) -> bool:
    if left == right:
        return True
    common = 0
    for a, b in zip(left, right):
        if a != b:
            break
        common += 1
    return common >= 4 and max(len(left), len(right)) - common <= 3


def _prefix(short: str, full: str) -> bool:
    left, right = _words(short), _words(full)
    return 2 <= len(left) < len(right) and all(_compatible(a, b) for a, b in zip(left, right))


def _forms(key: tuple[str, str], group: dict) -> list[str]:
    return [key[1], *group.get("variants", [])]


def _spans(text: str, forms: list[str]) -> list[tuple[int, int]]:
    return sorted({
        match.span() for form in forms
        for match in re.finditer(r"(?<!\w)" + re.escape(form) + r"(?!\w)", text, re.IGNORECASE)
    })


def find_candidates(groups: dict[tuple[str, str], dict], text: str) -> list[dict]:
    organizations = {key: _forms(key, group) for key, group in groups.items() if key[0] == "orgName"}
    candidates = []
    for key, forms in organizations.items():
        if any(len(_words(form)) < 2 for form in forms):
            continue
        # A spelling which is another group's complete canonical name is not a disposable prefix.
        if any(_words(form) == _words(other[1]) for other in organizations if other != key for form in forms):
            continue
        targets = [
            other for other, spellings in organizations.items() if other != key
            and all(any(_prefix(form, full) for full in spellings) for form in forms)
        ]
        if not targets:
            continue
        full_spans = _spans(text, [form for target in targets for form in organizations[target]])
        snippets = []
        last_end = -1
        for start, end in _spans(text, forms):
            if start < last_end or any(a <= start and end < b for a, b in full_spans):
                continue
            snippets.append(" ".join(text[max(0, start - SNIPPET_WINDOW):end + SNIPPET_WINDOW].split()))
            last_end = end
            if len(snippets) == MAX_SNIPPETS:
                break
        if snippets:
            candidates.append({"short_key": key, "targets": targets, "context": "\n[...]\n".join(snippets)})
    return candidates[:MAX_CANDIDATES]


def _verify(candidate: dict, title: str, document_id: int | None, template) -> tuple[str, str] | None:
    from library.ai import ai_ask

    names = [key[1] for key in candidate["targets"]]
    schema = {
        "type": "json_schema",
        "json_schema": {
            "name": "ner_org_short_name_verification", "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "choice": {"type": "string", "enum": [*names, "none", "uncertain"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "rationale": {"type": "string"},
                },
                "required": ["choice", "confidence", "rationale"], "additionalProperties": False,
            },
        },
    }
    payload = json.dumps({
        "title": title, "short_name": candidate["short_key"][1],
        "candidates": names, "context": candidate["context"],
    }, ensure_ascii=False)
    prompt = resolve_document_analysis_prompt(TASK, template, payload=payload)
    response = ai_ask(
        prompt.user,
        model=_model(), temperature=0.0, max_token_count=MAX_RESPONSE_TOKENS,
        system_prompt=prompt.system, prompt_version=prompt.label,
        response_format=schema, operation="ner_org_short_name_verification", document_id=document_id,
    )
    result = json.loads(response.response_text)
    if (not isinstance(result, dict) or set(result) != {"choice", "confidence", "rationale"}
            or not isinstance(result["rationale"], str)):
        return None
    if result["choice"] in names and result["confidence"] in ("high", "medium"):
        return result["choice"], prompt.label
    return None


def merge_confirmed_short_names(
    groups: dict[tuple[str, str], dict], text: str, title: str = "", document_id: int | None = None,
) -> list[tuple[str, str]]:
    """Merge verified prefixes, preserving counts, variants and raw lemmas; failures retain the groups."""

    def verify(candidate: dict) -> tuple[str, str] | None:
        try:
            return _verify(candidate, title, document_id, template)
        except json.JSONDecodeError:
            logger.warning("Organization short name verdict for %r is not valid JSON (document %s); not merging",
                           candidate["short_key"][1], document_id)
        except (Exception, SystemExit):  # noqa: BLE001 — config loading may exit on backend failure
            logger.warning("Organization short name check failed for document %s", document_id, exc_info=True)
        return None

    merged = []
    candidates = find_candidates(groups, text)
    template = load_active_prompt(TASK, TASK) if candidates else None
    for candidate, verdict in zip(candidates, map_llm_calls(verify, candidates)):
        short_key = candidate["short_key"]
        if verdict is None:
            continue
        choice, prompt_version = verdict
        target_key = ("orgName", choice)
        if short_key not in groups or target_key not in groups:
            continue
        short, target = groups[short_key], groups[target_key]
        target.setdefault("prompt_evidence", []).extend([
            *short.get("prompt_evidence", []),
            {"kind": "org_short_name", "forms": list(dict.fromkeys(_forms(short_key, short))),
             "prompt_version": prompt_version},
        ])
        target["count"] += short["count"]
        seen = {target_key[1].casefold(), *(form.casefold() for form in target.get("variants", []))}
        for form in _forms(short_key, short):
            if form.casefold() not in seen:
                target.setdefault("variants", []).append(form)
                seen.add(form.casefold())
        target["raw_lemmas"] = list(dict.fromkeys([
            *target.get("raw_lemmas", []), *short.get("raw_lemmas", []),
        ]))
        del groups[short_key]
        merged.append((short_key[1], target_key[1]))
    return merged
