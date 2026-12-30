"""Confirm human names mistakenly labelled as organizations, with two LLM passes."""

from __future__ import annotations

import json
import logging
import re

from library import deploy_slot
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.config_loader import load_config
from library.entity_sense_classifier import _enabled
from library.llm_parallel import map_llm_calls
from library.org_ambiguous_words import PUBLIC_DOCUMENT_TYPES
from library.org_descriptors import identity_variants
from library.org_context_classifier import _snippets

TASK = "ner_org_person_verification"
logger = logging.getLogger(__name__)

# Leave room for eight verdicts with Polish rationales; invalid JSON still splits the batch.
MAX_CANDIDATES_PER_CALL = 8
MAX_RESPONSE_TOKENS = 2000
DEFAULT_MODEL = "openrouter/google/gemma-4-31b-it"

ORGANIZATION = "organization"
PERSON = "person"
PLACE = "place"
GROUP = "group"
THING = "thing"
PHRASE = "phrase"
UNCERTAIN = "uncertain"
HIGH = "high"
VALID_CLASSES = {ORGANIZATION, PLACE, GROUP, THING, PHRASE, PERSON, UNCERTAIN}
VALID_CONFIDENCES = {HIGH, "medium", "low"}

_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "ner_org_person_verification",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "class": {"type": "string", "enum": sorted(VALID_CLASSES)},
                            "confidence": {
                                "type": "string",
                                "enum": ["high", "medium", "low"],
                            },
                            "rationale": {"type": "string"},
                        },
                        "required": ["id", "class", "confidence", "rationale"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["results"],
            "additionalProperties": False,
        },
    },
}



def _model(config=None) -> str:
    config = load_config() if config is None else config
    return config.get("NER_ORG_PERSON_MODEL") or DEFAULT_MODEL


def _candidate_payloads(session, text: str, groups: dict) -> list[dict]:
    """Include unknown names and bare registry rows; protect curated identities."""
    from library.organization_registry import resolve_alias

    candidates = []
    for (entity_type, entity_text), group in groups.items():
        words = entity_text.split()
        if (entity_type != "orgName" or not 1 <= len(words) <= 3
                or not all(word[0].isupper() for word in words)
                or entity_text.isupper() or any(char.isdigit() for char in entity_text)
                or group.get("pseudonym") or group.get("explicit_media")
                or group.get("manual") or group.get("source") == "manual"):
            continue
        terms = list(dict.fromkeys([entity_text, *identity_variants(group)]))
        try:
            organizations = [resolve_alias(session, term) for term in terms]
            if any(org is not None and (org.organization_type or org.description) for org in organizations):
                continue
        except (Exception, SystemExit):
            logger.exception("Organization lookup failed for %r; retaining entity", entity_text)
            continue
        snippets = _snippets(text, terms)
        if snippets:
            candidates.append({
                "key": (entity_type, entity_text), "entity_text": entity_text,
                "context": "\n[...]\n".join(snippets),
            })
    return candidates


def _classify_batch(batch: list[dict], title: str, document_id: int, model: str, template) -> list[dict]:
    from library.ai import ai_ask

    items = [
        {"id": index, "candidate": item["entity_text"], "context": item["context"]}
        for index, item in enumerate(batch)
    ]
    prompt = resolve_document_analysis_prompt(
        TASK, template, title=title, items=json.dumps(items, ensure_ascii=False),
    )
    response = ai_ask(
        prompt.user,
        model=model,
        temperature=0.0,
        max_token_count=MAX_RESPONSE_TOKENS,
        system_prompt=prompt.system, prompt_version=prompt.label,
        response_format=_RESPONSE_SCHEMA,
        operation="ner_org_person_verification",
        document_id=document_id,
    )
    # Same fenced-JSON convention as article_extractor._parse_llm_json_response.
    response_text = response.response_text.strip()
    if response_text.startswith("```"):
        response_text = re.sub(r'^```(?:json)?\s*', '', response_text)
        response_text = re.sub(r'\s*```$', '', response_text)
    payload = json.loads(response_text)
    if not isinstance(payload, dict) or set(payload) != {"results"} or not isinstance(payload["results"], list):
        return []
    raw_results = payload["results"]
    by_id = {}
    seen_ids = set()
    for result in raw_results:
        if (not isinstance(result, dict) or set(result) != {"id", "class", "confidence", "rationale"}
                or type(result["id"]) is not int
                or result["id"] in seen_ids or not isinstance(result["rationale"], str)):
            return []
        seen_ids.add(result["id"])
        if result["id"] not in range(len(batch)):
            continue  # Bielik may append verdicts for candidates that were never sent.
        by_id[result["id"]] = result
    classified = []
    for index, item in enumerate(batch):
        result = by_id.get(index)
        if not result:
            continue
        predicted_class = result.get("class")
        confidence = result.get("confidence")
        if predicted_class not in VALID_CLASSES or confidence not in VALID_CONFIDENCES:
            continue
        classified.append({
            **item,
            "predicted_class": predicted_class,
            "confidence": confidence,
            "rationale": str(result.get("rationale") or "")[:500],
            "model": model,
            "prompt_version": prompt.label,
            "dropped": predicted_class in {PERSON, PHRASE} and confidence == HIGH,
        })
    return classified


def _classify_with_split(batch: list[dict], title: str, document_id: int, model: str, template) -> list[dict]:
    """_classify_batch(), halving the batch when the answer is not valid JSON.

    A truncated answer must not cost the verdicts of the whole batch; a single
    candidate that still cannot be parsed is retained (fail open, like any other
    classifier failure). Other exceptions propagate to the caller.
    """
    try:
        return _classify_batch(batch, title, document_id, model, template)
    except json.JSONDecodeError:
        if len(batch) == 1:
            logger.warning(
                "Organization context verdict for %r is not valid JSON (document %s); retaining candidate",
                batch[0]["entity_text"], document_id,
            )
            return []
        middle = len(batch) // 2
        return (
            _classify_with_split(batch[:middle], title, document_id, model, template)
            + _classify_with_split(batch[middle:], title, document_id, model, template)
        )


def _classify_all(candidates: list[dict], title: str, document_id: int, model: str, template) -> list[dict]:
    """Every candidate in bounded batches, several at a time; a failed batch retains its candidates (fail open)."""

    def classify(batch: list[dict]) -> list[dict]:
        try:
            return _classify_with_split(batch, title, document_id, model, template)
        except (Exception, SystemExit):
            logger.exception(
                "Contextual organization verification failed for document %s; retaining batch",
                document_id,
            )
            return []

    batches = [
        candidates[start:start + MAX_CANDIDATES_PER_CALL]
        for start in range(0, len(candidates), MAX_CANDIDATES_PER_CALL)
    ]
    return [result for results in map_llm_calls(classify, batches) for result in results]


def _second_pass_order(candidates: list[dict]) -> list[dict]:
    """The same candidates with different batch neighbours (reversed, then rotated by half a batch)."""
    reordered = list(reversed(candidates))
    shift = (MAX_CANDIDATES_PER_CALL // 2) % len(reordered) if reordered else 0
    return reordered[shift:] + reordered[:shift]


def classify_candidates(
    candidates: list[dict], title: str, document_id: int | None, model: str, *, template=None,
) -> list[dict]:
    """Require two agreeing passes before retyping a person or dropping a phrase."""
    if not candidates:
        return []
    if template is None:
        template = load_active_prompt(TASK, TASK)
    results = _classify_all(candidates, title, document_id, model, template)
    if not any(result["dropped"] for result in results):
        return results
    second = _classify_all(_second_pass_order(candidates), title, document_id, model, template)
    confirmations = {result["entity_text"]: result for result in second}
    confirmations.update((result["entity_text"], result) for result in second if result["dropped"])
    for result in results:
        if not result["dropped"]:
            continue
        confirmation = confirmations.get(result["entity_text"])
        if confirmation is not None:
            result["confirmation_prompt_version"] = confirmation.get("prompt_version")
        if (confirmation is None or not confirmation["dropped"]
                or confirmation["predicted_class"] != result["predicted_class"]):
            result["dropped"] = False
            result["rationale"] = (result["rationale"] + " [niepotwierdzone drugim przebiegiem]")[:500]
    return results


def classify_org_person_candidates(
    session,
    text: str,
    title: str,
    groups: dict,
    document_id: int,
    document_type=None,
) -> list[dict]:
    """Classify candidates in bounded batches; failures retain every entity."""
    try:
        if getattr(document_type, "name", document_type) not in PUBLIC_DOCUMENT_TYPES:
            return []
        candidates = _candidate_payloads(session, text, groups)
        if not candidates:
            return []
        config = load_config()
        if not _enabled(config.get("OPENROUTER_ENABLED", False)) or not deploy_slot.openrouter_api_key(config):
            return []
        return classify_candidates(candidates, title, document_id, _model(config))
    except (Exception, SystemExit):
        logger.exception("Contextual organization verification failed for document %s; retaining entities", document_id)
        return []
