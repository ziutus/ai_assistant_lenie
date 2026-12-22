"""Contextual verification of person candidates and explicitly named media."""

from __future__ import annotations

import json
import logging
import re

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.llm_parallel import map_llm_calls
from library.org_descriptors import identity_variants
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

TASK = "ner_person_context_verification"

# 20 candidates need more than the 700-token answer limit (doc #11274: two of three batches of 20
# came back cut off, the whole batch kept every entity). 8 matches the place classifier.
MAX_CANDIDATES_PER_CALL = 8
MAX_SNIPPETS = 2
SNIPPET_WINDOW = 180

PERSON = "person"
NOT_PERSON = "not_person"
UNCERTAIN = "uncertain"
HIGH = "high"
VALID_CLASSES = {PERSON, NOT_PERSON, UNCERTAIN}
VALID_CONFIDENCES = {HIGH, "medium", "low"}

_MEDIA_TITLE = re.compile(
    r'\b(?:dziennik|gazet[ayę]|agencj[aię])[^\S\n]+(?:"([^"\n]+)"|„([^”\n]+)”|“([^”\n]+)”)',
    re.IGNORECASE,
)


def explicit_media_candidates(groups, text):
    """Yield person groups whose surface is explicitly introduced as a quoted media title."""
    titles = {
        " ".join(next(value for value in match.groups() if value is not None).split()).casefold()
        for match in _MEDIA_TITLE.finditer(text)
    }
    for (entity_type, name), group in groups.items():
        if entity_type != "persName" or len(name.split()) < 2 or group.get("manual") or group.get("pseudonym"):
            continue
        forms = {" ".join(value.split()).casefold() for value in (identity_variants(group) or [name])}
        if forms & titles:
            yield name

_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "ner_person_context_verification",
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
                            "class": {"type": "string", "enum": [PERSON, NOT_PERSON, UNCERTAIN]},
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



def _model() -> str:
    return load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL


def _snippets(text: str, terms: list[str]) -> list[str]:
    lowered = text.casefold()
    found: list[tuple[int, str]] = []
    seen_positions: set[int] = set()
    for term in terms:
        needle = term.strip()
        if not needle:
            continue
        start = 0
        while len(found) < MAX_SNIPPETS:
            index = lowered.find(needle.casefold(), start)
            if index < 0:
                break
            if index not in seen_positions:
                excerpt = text[
                    max(0, index - SNIPPET_WINDOW):
                    min(len(text), index + len(needle) + SNIPPET_WINDOW)
                ].strip()
                found.append((index, excerpt))
                seen_positions.add(index)
            start = index + max(1, len(needle))
    return [excerpt for _, excerpt in sorted(found)[:MAX_SNIPPETS]]


def _candidate_payloads(text: str, groups: dict) -> list[dict]:
    candidates = []
    for (entity_type, entity_text), group in groups.items():
        if entity_type != "persName" or len(entity_text.split()) != 1:
            continue
        if group.get("pseudonym"):
            continue  # backed by an explicit cue ("ps. „X”"), not a guess to be second-guessed by the model
        terms = list(dict.fromkeys([*group.get("variants", []), entity_text]))
        snippets = _snippets(text, terms)
        if snippets:
            candidates.append({
                "key": (entity_type, entity_text),
                "entity_text": entity_text,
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
        max_token_count=700,
        system_prompt=prompt.system, prompt_version=prompt.label,
        response_format=_RESPONSE_SCHEMA,
        operation=TASK,
        document_id=document_id,
    )
    payload = json.loads(response.response_text)
    raw_results = payload.get("results", [])
    by_id = {
        result["id"]: result
        for result in raw_results
        if isinstance(result, dict) and isinstance(result.get("id"), int)
    }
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
            "prompt_version": prompt.label,
            "predicted_class": predicted_class,
            "confidence": confidence,
            "rationale": str(result.get("rationale") or "")[:500],
            "model": model,
            "dropped": predicted_class == NOT_PERSON and confidence == HIGH,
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
                "Person context verdict for %r is not valid JSON (document %s); retaining candidate",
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
        except Exception:
            logger.exception(
                "Contextual person verification failed for document %s; retaining batch",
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
    """Verdicts for `candidates` ({"entity_text", "context"}); a drop needs two agreeing passes.

    The 11B model's answer depends on the other candidates in its batch: on doc #11274 the same real
    surname (a mis-heard "Bessent") was `not_person`/`high` in one batch order and `person` in another.
    So a candidate marked for dropping in the first pass is dropped only when a second pass over the
    same candidates in a different batch order says the same. Anything unconfirmed, or that failed in the
    second pass, is kept (an unwanted entity can be deleted by hand, a lost person is silently gone).
    """
    if not candidates:
        return []
    if template is None:
        template = load_active_prompt(TASK, TASK)
    results = _classify_all(candidates, title, document_id, model, template)
    if not any(result["dropped"] for result in results):
        return results
    second = _classify_all(_second_pass_order(candidates), title, document_id, model, template)
    by_name = {result["entity_text"]: result for result in second}
    for result in results:
        if not result["dropped"]:
            continue
        confirmation = by_name.get(result["entity_text"])
        if confirmation:
            result["confirmation_prompt_version"] = confirmation["prompt_version"]
        if not confirmation or not confirmation["dropped"]:
            result["dropped"] = False
            result["rationale"] = (result["rationale"] + " [niepotwierdzone drugim przebiegiem]")[:500]
    return results


def classify_single_word_person_candidates(
    text: str,
    title: str,
    groups: dict,
    document_id: int,
) -> list[dict]:
    """Classify candidates in bounded batches; failures retain every entity."""
    candidates = _candidate_payloads(text, groups)
    if not candidates:
        return []
    return classify_candidates(candidates, title, document_id, _model())
