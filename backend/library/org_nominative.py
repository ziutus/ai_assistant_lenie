"""Nominative form of a new multiword organization mentioned only in an oblique case.

The text may never use the nominative ("Koronnej Służby Prokuratorskiej", "Białym Domu"), and
spaCy's per-token lemma breaks adjective agreement ("Koronny służba prokuratorski"), so a new
registry row would be named after the inflected surface (doc #11365). The model only proposes;
``stems_match()`` rejects anything that is not the same words in another inflection.
"""

import json
import logging

from unidecode import unidecode

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

TASK = "ner_org_nominative"
MAX_CALLS_PER_DOCUMENT = 20
_CONTEXT_WIDTH = 200

_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": TASK,
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"nominative": {"type": "string"}},
            "required": ["nominative"],
            "additionalProperties": False,
        },
    },
}


def is_candidate(name: str) -> bool:
    """Multiword only; a span cut off after an abbreviation ("Sojuszu ds.") is not a whole name."""
    words = name.split()
    return len(words) >= 2 and not words[-1].endswith(".")


def stems_match(original: str, proposed: str) -> bool:
    """The same words in the same order, each differing only in its inflectional ending."""
    before, after = original.split(), proposed.split()
    if len(before) != len(after):
        return False
    for old, new in zip(before, after):
        if old == new:
            continue
        # Abbreviations and acronyms do not inflect by their stem.
        if old.isupper() or new.isupper() or "." in old or old[0].isupper() != new[0].isupper():
            return False
        a, b = unidecode(old).casefold(), unidecode(new).casefold()
        shorter = min(len(a), len(b))
        common = 0
        while common < shorter and a[common] == b[common]:
            common += 1
        if shorter < 3 or common < max(3, shorter - 2) or abs(len(a) - len(b)) > 4:
            return False
    return True


def propose_nominative(name: str, text: str, title: str, *, document_id: int | None = None,
                       get_template=None, evidence: dict | None = None) -> str | None:
    """The nominative of ``name``, or None (already nominative, unusable answer, model failure)."""
    if not is_candidate(name):
        return None
    index = text.find(name)
    if index < 0:
        return None
    context = " ".join(text[max(0, index - _CONTEXT_WIDTH):index + len(name) + _CONTEXT_WIDTH].split())
    try:
        from library.ai import ai_ask

        template = get_template() if get_template else load_active_prompt(TASK, TASK)
        prompt = resolve_document_analysis_prompt(
            TASK, template,
            payload=json.dumps({"title": title, "name": name, "context": context}, ensure_ascii=False),
        )
        response = ai_ask(
            prompt.user,
            model=load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL,
            temperature=0.0,
            max_token_count=100,
            system_prompt=prompt.system,
            prompt_version=prompt.label,
            response_format=_RESPONSE_SCHEMA,
            operation=TASK,
            document_id=document_id,
        )
        answer = response.response_text
        proposed = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])["nominative"]
        proposed = " ".join(str(proposed).split())
    except Exception:
        logger.warning("Organization nominative failed for %r (document %s)", name, document_id, exc_info=True)
        return None
    if proposed == name or not stems_match(name, proposed):
        if proposed != name:
            logger.info("Organization nominative %r rejected for %r: stems differ", proposed, name)
        return None
    if evidence is not None:
        evidence.update(kind="org_nominative", form=name, prompt_version=prompt.label)
    return proposed
