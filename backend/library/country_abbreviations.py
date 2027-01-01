"""Country abbreviations that need a contextual LLM check before they count as a country.

country_gazetteer matches names and unambiguous abbreviations ("USA", "RPA"). Some
abbreviations are shared with something else — "DRK" is the Democratic Republic of the
Congo in a mining story and the German Red Cross (Deutsches Rotes Kreuz) in another —
so a gazetteer hit alone would mislabel every mention. Here the abbreviation is only a
candidate: a cheap Bielik call sees the text around it and answers whether the mention
is the country. Anything but a confident "country" leaves the mention untouched.

Matching is case-sensitive and whole-word ("DRK", never "drk" inside a word). The list is
closed and curated; add an entry only when the abbreviation is a real shorthand for the
country in Polish text.
"""

from __future__ import annotations

import json
import logging
import re

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

TASK = "ner_country_abbreviation_verification"

# abbreviation -> canonical Polish name in country_gazetteer._COUNTRY_DATA
COUNTRY_ABBREVIATIONS: dict[str, str] = {
    "DRK": "Demokratyczna Republika Konga",
    "DRC": "Demokratyczna Republika Konga",
    "ZEA": "Zjednoczone Emiraty Arabskie",
    "KRLD": "Korea Północna",
}

MAX_SNIPPETS = 3
SNIPPET_WINDOW = 200
MAX_RESPONSE_TOKENS = 600

COUNTRY = "country"
OTHER = "other"
UNCERTAIN = "uncertain"
CONFIRMING_CONFIDENCE = {"high", "medium"}

_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "ner_country_abbreviation_verification",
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
                            "class": {"type": "string", "enum": [COUNTRY, OTHER, UNCERTAIN]},
                            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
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


def _pattern(abbreviation: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(abbreviation) + r"(?!\w)")


def find_abbreviation_candidates(text: str) -> list[dict]:
    """Abbreviations present in `text`, each with its mention count and a few context snippets."""
    candidates = []
    for abbreviation, country in COUNTRY_ABBREVIATIONS.items():
        matches = list(_pattern(abbreviation).finditer(text))
        if not matches:
            continue
        snippets = [
            text[max(0, match.start() - SNIPPET_WINDOW):match.end() + SNIPPET_WINDOW].strip()
            for match in matches[:MAX_SNIPPETS]
        ]
        candidates.append({
            "abbreviation": abbreviation,
            "country": country,
            "count": len(matches),
            "context": "\n[...]\n".join(snippets),
        })
    return candidates


def _classify(candidates: list[dict], title: str, document_id: int | None, model: str, template) -> list[dict]:
    from library.ai import ai_ask

    items = [
        {"id": index, "abbreviation": item["abbreviation"], "country": item["country"], "context": item["context"]}
        for index, item in enumerate(candidates)
    ]
    prompt = resolve_document_analysis_prompt(
        TASK, template, title=title, items=json.dumps(items, ensure_ascii=False),
    )
    response = ai_ask(
        prompt.user, model=model, temperature=0.0, max_token_count=MAX_RESPONSE_TOKENS,
        system_prompt=prompt.system, prompt_version=prompt.label, response_format=_RESPONSE_SCHEMA,
        operation=TASK, document_id=document_id,
    )
    by_id = {
        result["id"]: result
        for result in json.loads(response.response_text).get("results", [])
        if isinstance(result, dict) and isinstance(result.get("id"), int)
    }
    verdicts = []
    for index, item in enumerate(candidates):
        result = by_id.get(index)
        if not result or result.get("class") not in {COUNTRY, OTHER, UNCERTAIN}:
            continue
        verdicts.append({
            **item,
            "prompt_version": prompt.label,
            "predicted_class": result["class"],
            "confidence": result.get("confidence"),
            "rationale": str(result.get("rationale") or "")[:500],
            "is_country": result["class"] == COUNTRY and result.get("confidence") in CONFIRMING_CONFIDENCE,
        })
    return verdicts


def classify_country_abbreviations(text: str, title: str = "", document_id: int | None = None, *,
                                   model: str | None = None) -> list[dict]:
    """Verdicts for the abbreviations found in `text`; `is_country` marks the confirmed ones.

    Fails open: no candidates means no LLM call, and any LLM/JSON failure confirms nothing,
    so the mentions keep whatever type NER gave them.
    """
    candidates = find_abbreviation_candidates(text)
    if not candidates:
        return []
    try:
        return _classify(
            candidates, title, document_id, model if model is not None else _model(), load_active_prompt(TASK, TASK),
        )
    except Exception:  # noqa: BLE001 — a classifier failure must never fail the entity refresh
        logger.warning("Country abbreviation check failed for document %s", document_id, exc_info=True)
        return []


def confirmed_country_abbreviations(text: str, title: str = "", document_id: int | None = None, *,
                                    model: str | None = None) -> dict[str, dict]:
    """{abbreviation: {"country", "count"}} for the abbreviations the LLM confirmed as the country."""
    return {
        verdict["abbreviation"]: {
            "country": verdict["country"], "count": verdict["count"], "prompt_version": verdict["prompt_version"],
        }
        for verdict in classify_country_abbreviations(text, title, document_id, model=model)
        if verdict["is_country"]
    }
