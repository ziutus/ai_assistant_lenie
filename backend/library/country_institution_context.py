"""Contextual country resolution for otherwise unresolved state institutions."""

import json
import logging

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.country_gazetteer import detect_countries
from library.llm_parallel import map_llm_calls
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

TASK = "ner_institution_country"
MAX_BATCH = 8
CONTEXT_WINDOW = 500
UNKNOWN = "uncertain"


def _verify(batch, countries, heading, document_id, template):
    from library.ai import ai_ask

    verdict_schema = {
        "type": "object", "properties": {
            "number": {"type": "integer"},
            "country": {"type": "string", "enum": [*countries, UNKNOWN]},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "rationale": {"type": "string"},
        }, "required": ["number", "country", "confidence", "rationale"], "additionalProperties": False,
    }
    prompt = resolve_document_analysis_prompt(
        TASK, template, payload=json.dumps({"chapter": heading, "countries": countries, "mentions": batch}, ensure_ascii=False),
    )
    response = ai_ask(
        prompt.user,
        model=load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL,
        temperature=0.0, max_token_count=256 + 200 * len(batch), system_prompt=prompt.system, prompt_version=prompt.label,
        response_format={"type": "json_schema", "json_schema": {
            "name": "ner_institution_country", "strict": True, "schema": {
                "type": "object", "properties": {"mentions": {"type": "array", "items": verdict_schema}},
                "required": ["mentions"], "additionalProperties": False,
            },
        }}, operation=TASK, document_id=document_id,
    )
    result = json.loads(response.response_text)
    if not isinstance(result, dict) or set(result) != {"mentions"} or not isinstance(result["mentions"], list):
        raise ValueError("Invalid institution country result")
    verdicts = {}
    for verdict in result["mentions"]:
        if (not isinstance(verdict, dict) or set(verdict) != {"number", "country", "confidence", "rationale"}
                or type(verdict["number"]) is not int or verdict["number"] in verdicts
                or verdict["country"] not in [*countries, UNKNOWN]
                or verdict["confidence"] not in ("high", "medium", "low")
                or not isinstance(verdict["rationale"], str)):
            raise ValueError("Invalid institution country verdict")
        verdicts[verdict["number"]] = verdict["country"] if (
            verdict["country"] != UNKNOWN and verdict["confidence"] == "high"
        ) else None
    if set(verdicts) != {mention["number"] for mention in batch}:
        raise ValueError("Incomplete institution country verdicts")
    return [(verdicts[mention["number"]], prompt.label) for mention in batch]


def classify_institution_countries(section, mentions, *, document_id=None, get_template=None):
    """Return one country or None per mention; a failed batch remains unresolved."""
    countries = [entry.name_pl for entry in detect_countries(section.heading + "\n" + section.body)]
    if not countries or not mentions:
        return [None] * len(mentions)
    candidates = []
    for number, mention in enumerate(mentions, 1):
        start, end = mention["head"]
        body = section.body
        context = body[max(0, start - CONTEXT_WINDOW):start] + "[[" + body[start:end] + "]]" + body[end:end + CONTEXT_WINDOW]
        institution = mention["institution"]
        candidates.append({"number": number, "institution": institution.canonical, "named": institution.named,
                           "context": " ".join(context.split())})

    template = get_template() if get_template is not None else load_active_prompt(TASK, TASK)

    def verify(batch):
        try:
            return _verify(batch, countries, section.heading, document_id, template)
        except (Exception, SystemExit):
            logger.warning("Institution country verification failed for document %s", document_id, exc_info=True)
            return [(None, None)] * len(batch)

    batches = [candidates[start:start + MAX_BATCH] for start in range(0, len(candidates), MAX_BATCH)]
    verdicts = [verdict for batch in map_llm_calls(verify, batches) for verdict in batch]
    for mention, (_, version) in zip(mentions, verdicts, strict=True):
        if version is not None:
            mention["prompt_version"] = version
    return [country for country, _ in verdicts]
