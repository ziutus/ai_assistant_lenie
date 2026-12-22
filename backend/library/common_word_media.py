"""Closed, document-local media senses of common words; never global aliases."""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from collections import Counter

from unidecode import unidecode

from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.llm_parallel import map_llm_calls

TASK = "ner_common_word_media_verification"
logger = logging.getLogger(__name__)
MEDIA_FORMS = {"Telewizja Republika": ("republika", "republiki", "republice", "republikę", "republiką")}
CANONICAL = "Telewizja Republika"
MAX_CANDIDATES = 48
MAX_CANDIDATES_PER_CALL = 6
SNIPPET_WINDOW = 200
MAX_RESPONSE_TOKENS = 900
_BARE = re.compile(r"(?<!\w)(?:" + "|".join(MEDIA_FORMS[CANONICAL]) + r")(?!\w)", re.I)
_EXPLICIT = re.compile(r"(?<!\w)(?:TV|telewizj\w*)\s+" + _BARE.pattern, re.I)
_STATE = re.compile(r"^(islamsk|ludow|federaln|czesk|dominikan|srodkow|poludniow|zielonego|konga|weimarsk|rzymsk)")
_ORDINAL = re.compile(r"^(pierwsz|drug|trzec|czwart|piat|szost|siodm|osm|dziewiat|dziesiat)\w*$")
_CUE = re.compile(r"\b(?:tvn\b|tvp\b|polsat\b|telewiz|stacj|kanal|anten|oglada|przelacz|dziennikarz|redaktor|widz)")
_CLASSES = ["television", "state_or_system", "other", "uncertain"]
_CONFIDENCES = ["high", "medium", "low"]
_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "ner_common_word_media_verification", "strict": True,
        "schema": {
            "type": "object", "additionalProperties": False, "required": ["results"],
            "properties": {"results": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"id": {"type": "integer"},
                               "class": {"type": "string", "enum": _CLASSES},
                               "confidence": {"type": "string", "enum": _CONFIDENCES}},
                "required": ["id", "class", "confidence"],
            }}},
        },
    },
}


def is_common_word_media(value: str) -> bool:
    return unidecode(value).strip().casefold() in {unidecode(form) for form in MEDIA_FORMS[CANONICAL]}


def _model() -> str:
    return load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL


def find_candidates(text: str) -> list[dict]:
    """Original offsets and separately marked snippets, after cheap closed-list gates."""
    explicit = list(_EXPLICIT.finditer(text))
    candidates = []
    for match in _BARE.finditer(text):
        start, end = match.span()
        if any(item.start() <= start < item.end() for item in explicit):
            continue
        following = re.match(r"[\s-]+([^\W\d_]+)", text[end:])
        if following:
            word = following[1]
            if _STATE.match(unidecode(word).casefold()):
                continue
            if word[0].isupper() and word.casefold() not in {"tvn", "tvp", "polsat"}:
                continue
        previous = re.search(r"([^\W\d_]+)[\s-]+$", text[:start])
        if previous and _ORDINAL.fullmatch(unidecode(previous[1]).casefold()):
            continue
        left, right = text[max(0, start - SNIPPET_WINDOW):start], text[end:end + SNIPPET_WINDOW]
        if not explicit and not _CUE.search(unidecode(left + " " + right).casefold()):
            continue
        candidates.append({"id": len(candidates), "start": start, "end": end, "surface": match[0],
                           "context": left + "<mention>" + match[0] + "</mention>" + right})
        if len(candidates) == MAX_CANDIDATES:
            break
    return candidates


def _classify_batch(batch: list[dict], title: str, document_id: int | None, model: str, template) -> list[dict]:
    from library.ai import ai_ask

    # Each parallel call owns its schema; never mutate the shared template.
    schema = deepcopy(_RESPONSE_SCHEMA)
    results_schema = schema["json_schema"]["schema"]["properties"]["results"]
    results_schema["minItems"] = results_schema["maxItems"] = len(batch)
    results_schema["items"]["properties"]["id"]["enum"] = [item["id"] for item in batch]
    payload = json.dumps({"mentions": [
        {"id": item["id"], "context": item["context"]} for item in batch
    ]}, ensure_ascii=False)
    prompt = resolve_document_analysis_prompt(TASK, template, payload=payload)
    response = ai_ask(
        prompt.user,
        model=model, temperature=0.0, max_token_count=MAX_RESPONSE_TOKENS,
        system_prompt=prompt.system, prompt_version=prompt.label, response_format=schema,
        operation="ner_common_word_media_verification", document_id=document_id,
    )
    result = json.loads(response.response_text)
    if not isinstance(result, dict) or set(result) != {"results"} or not isinstance(result["results"], list):
        return []
    by_id = {}
    expected = {item["id"] for item in batch}
    for item in result["results"]:
        if (not isinstance(item, dict) or set(item) != {"id", "class", "confidence"}
                or type(item["id"]) is not int or item["id"] in by_id
                or item["class"] not in _CLASSES or item["confidence"] not in _CONFIDENCES):
            return []
        if item["id"] not in expected:
            continue
        by_id[item["id"]] = item
    if set(by_id) != expected:
        return []
    return [{**item, "predicted_class": by_id[item["id"]]["class"],
             "confidence": by_id[item["id"]]["confidence"], "prompt_version": prompt.label,
             "is_television": by_id[item["id"]]["class"] == "television"
             and by_id[item["id"]]["confidence"] in ("high", "medium")} for item in batch]


def classify_common_word_media(
    text: str, title: str = "", document_id: int | None = None, model: str | None = None,
) -> list[dict]:
    """Classify bounded batches; a broken batch confirms nothing."""
    def verify(batch):
        try:
            return _classify_batch(batch, title, document_id, selected_model, template)
        except (Exception, SystemExit):
            logger.warning("Common-word media batch failed for document %s", document_id, exc_info=True)
            return []

    try:
        candidates = find_candidates(text)
        if not candidates:
            return []
        selected_model = model or _model()
        template = load_active_prompt(TASK, TASK)
        batches = [candidates[i:i + MAX_CANDIDATES_PER_CALL]
                   for i in range(0, len(candidates), MAX_CANDIDATES_PER_CALL)]
        return [item for batch in map_llm_calls(verify, batches) for item in batch]
    except (Exception, SystemExit):
        logger.warning("Common-word media step failed for document %s", document_id, exc_info=True)
        return []


def _manual(group: dict) -> bool:
    return bool(group.get("manual") or group.get("source") == "manual")


def merge_confirmed_media(groups: dict, text: str, title: str = "", document_id: int | None = None) -> None:
    """Stage all edits on a copy. Bare forms carry evidence, never identity or raw lemmas."""
    try:
        confirmed = [item for item in classify_common_word_media(text, title, document_id) if item["is_television"]]
        if not confirmed:
            return
        staged = deepcopy(groups)
        target_key = next((key for key, group in staged.items() if key[0] == "orgName" and any(
            _EXPLICIT.fullmatch(form) for form in [key[1], *group.get("variants", [])]
        )), ("orgName", CANONICAL))
        target = staged.setdefault(target_key, {"count": 0, "variants": []})
        if _manual(target):
            return
        surfaces = [item["surface"] for item in confirmed]
        evidence = [
            {"kind": "common_word_media", "form": item["surface"], "start": item["start"],
             "end": item["end"], "prompt_version": item["prompt_version"]}
            for item in confirmed if item.get("prompt_version")
        ]
        if evidence:
            target.setdefault("prompt_evidence", []).extend(evidence)
        # Aggregated NER has no spans: its excess over explicit mentions is the already-counted
        # bare evidence, bounded by confirmed surfaces actually present in that group.
        target_forms = {form.casefold() for form in target.get("variants", [])}
        already = min(max(0, target["count"] - len(list(_EXPLICIT.finditer(text)))),
                      sum(surface.casefold() in target_forms for surface in surfaces))
        available = Counter(surface.casefold() for surface in surfaces)
        for surface in target_forms:
            used = min(already, available[surface])
            available[surface] -= used
            already -= used
        target["count"] += sum(available.values())
        for key, group in list(staged.items()):
            forms = [key[1], *group.get("variants", [])]
            if (key == target_key or key[0] not in {"orgName", "placeName", "geogName"}
                    or _manual(group) or not all(is_common_word_media(form) for form in forms)):
                continue
            # Match actual surfaces, not just the common lemma: a state occurrence with
            # another inflection must not lose its count to a television occurrence.
            source_forms = {form.casefold() for form in group.get("variants", [])} or {key[1].casefold()}
            for surface in source_forms:
                taken = min(available[surface], group["count"])
                group["count"] -= taken
                available[surface] -= taken
            if group["count"] == 0:
                del staged[key]
        for field in ("variants", "descriptor_variants"):
            target[field] = list(dict.fromkeys([*target.get(field, []), *surfaces,
                                              *(form for form in target.get("variants", [])
                                                if is_common_word_media(form))]))
        if "raw_lemmas" in target:
            target["raw_lemmas"] = [form for form in target["raw_lemmas"] if not is_common_word_media(form)]
    except (Exception, SystemExit):
        logger.warning("Common-word media merge failed for document %s", document_id, exc_info=True)
        return
    groups.clear()
    groups.update(staged)
