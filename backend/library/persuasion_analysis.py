"""Persuasion techniques in a text: grounded findings, each with the support the text itself gives the thesis.

The prompt is a versioned template (``persuasion_analysis``). A paid model answers through the REST route; the
``/lenie-persuasion-analysis`` skill gets the same rendered prompts and sends its findings back. Both are checked
here. The whole text is read, in fragments: nothing is cut off.
"""

from __future__ import annotations

import hashlib
import json
import re

from library import prompt_templates
from library.pr_analysis import _compact
from library.timeline_events import split_timeline_fragments

TECHNIQUES = prompt_templates.PERSUASION_TECHNIQUES
SUPPORT = ("argument_in_text", "no_argument")
STATUSES = ("proposed", "confirmed", "rejected")  # what a reviewer may set
# "borderline": the model could not tell whether the passage is a technique; kept apart until a reviewer decides.
OPEN_STATUSES = ("proposed", "borderline")
STORED_STATUSES = (*STATUSES, "borderline")
FRAGMENT_CHARS = 30_000
MAX_OUTPUT_TOKENS = 4000
MAX_FINDINGS_PER_FRAGMENT = 10
MAX_BORDERLINE_PER_FRAGMENT = 5
MIN_QUOTE_CHARS = 12  # of letters and digits


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT, _OPTIONAL = {"type": "string"}, {"type": ["string", "null"]}
SCHEMA = _object({"findings": {"type": "array", "items": _object({
    "code": {"type": "string", "enum": list(TECHNIQUES)}, "who": _TEXT, "thesis": _TEXT, "quote": _TEXT,
    "signal_phrase": _OPTIONAL, "support": {"type": "string", "enum": list(SUPPORT)},
    "support_quote": _OPTIONAL, "explanation": _TEXT, "borderline": {"type": "boolean"}, "doubt": _OPTIONAL,
})}})
RESPONSE_FORMAT = {"type": "json_schema",
                   "json_schema": {"name": "persuasion_techniques", "strict": True, "schema": SCHEMA}}


def clean_text(text: str) -> str:
    """The text a model reads: without the reader's link and image markers."""
    return re.sub(r" ?\[(?:link|img)\d+\]", "", text or "").strip()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def render_prompts(instructions: str, *, title: str, text: str) -> list[str]:
    template = prompt_templates.contract_template(prompt_templates.TASK_PERSUASION, instructions)
    return [prompt_templates.render(template, title=title, text=fragment)
            for fragment in split_timeline_fragments(clean_text(text), FRAGMENT_CHARS)]


def input_size(instructions: str, *, title: str, text: str) -> dict:
    """Size of one run before it is made; tokens are an estimate (about 3 characters each)."""
    prompts = render_prompts(instructions, title=title, text=text)
    return {
        "words": len(text.split()), "characters": len(text), "fragments": len(prompts),
        "estimated_input_tokens": -(-sum(map(len, prompts)) // 3),
        "max_output_tokens": MAX_OUTPUT_TOKENS * len(prompts),
    }


def parse_answer(raw: str) -> list:
    """The ``findings`` list of one model answer."""
    if not isinstance(raw, str) or raw.find("{") < 0:
        raise ValueError("model answer has no JSON object")
    data, _ = json.JSONDecoder().raw_decode(raw[raw.find("{"):])
    if not isinstance(data.get("findings"), list):
        raise ValueError("model answer is missing the findings list")
    return data["findings"]


def _is_borderline(item) -> bool:
    return isinstance(item, dict) and item.get("borderline") is True


def limit_fragment(findings: list) -> list:
    """The answer limits of one fragment, counted separately for sure and borderline findings."""
    return ([item for item in findings if not _is_borderline(item)][:MAX_FINDINGS_PER_FRAGMENT]
            + [item for item in findings if _is_borderline(item)][:MAX_BORDERLINE_PER_FRAGMENT])


def ground(findings: list, text: str) -> tuple[list[dict], int]:
    """Keep findings whose quote stands in ``text``; unverifiable support and signal phrases are cleared.

    ``support`` becomes ``unverified`` when the model claims an argument it cannot quote.
    """
    haystack = _compact(clean_text(text))

    def grounded(quote) -> bool:
        needle = _compact(quote) if isinstance(quote, str) else ""
        return len(needle) >= MIN_QUOTE_CHARS and needle in haystack

    kept, rejected, seen = [], 0, set()
    for item in sorted(findings, key=_is_borderline):  # a sure finding wins over a borderline twin
        if not (isinstance(item, dict) and item.get("code") in TECHNIQUES and item.get("support") in SUPPORT
                and grounded(item.get("quote"))
                and all(isinstance(item.get(key), str) for key in ("who", "thesis", "explanation"))):
            rejected += 1
            continue
        key = item["code"], _compact(item["quote"])
        if key in seen:
            continue
        seen.add(key)
        phrase = item.get("signal_phrase")
        phrase = phrase.strip() if isinstance(phrase, str) else ""
        if not (phrase and len(phrase) <= 200 and _compact(phrase) and _compact(phrase) in _compact(item["quote"])):
            phrase = None
        support, support_quote = item["support"], None
        if support == "argument_in_text":
            candidate = item.get("support_quote")
            if grounded(candidate) and _compact(candidate) != _compact(item["quote"]):
                support_quote = candidate
            else:
                support = "unverified"
        borderline, doubt = _is_borderline(item), item.get("doubt")
        doubt = doubt.strip() if borderline and isinstance(doubt, str) else ""
        kept.append({"borderline": borderline, "doubt": doubt or None,
                     "code": item["code"], "quote": item["quote"], "signal_phrase": phrase,
                     "who": item["who"], "thesis": item["thesis"], "explanation": item["explanation"],
                     "support": support, "support_quote": support_quote})
    return kept, rejected
