"""Nominative form of a multiword name mentioned only in an oblique case.

The text may never use the nominative ("Koronnej Służby Prokuratorskiej", "Alexandrem Stubbem"), and
spaCy's lemma is then wrong, so a new registry row would be named after the inflected surface
(docs #11365, #11443). The model only proposes; ``stems_match()`` rejects anything that is not the
same words in another inflection. The prompt is few-shot and answers in plain text: asked for JSON,
Bielik v3.2 echoed the inflected name (no usable answer in 81 stored calls).
"""

import logging

from unidecode import unidecode

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

TASK = "ner_org_nominative"
MAX_CALLS_PER_DOCUMENT = 20
_CONTEXT_WIDTH = 200

PERSON_TASK = "ner_person_nominative"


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


def propose_nominative(name: str, *, document_id: int | None = None, get_template=None,
                       evidence: dict | None = None, task: str = TASK) -> str | None:
    """The nominative of ``name``, or None (already nominative, unusable answer, model failure)."""
    if not is_candidate(name):
        return None
    try:
        from library.ai import ai_ask

        template = get_template() if get_template else load_active_prompt(task, task)
        prompt = resolve_document_analysis_prompt(task, template, payload=name)
        response = ai_ask(
            prompt.user,
            model=load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL,
            temperature=0.0,
            max_token_count=100,
            system_prompt=prompt.system,
            prompt_version=prompt.label,
            operation=task,
            document_id=document_id,
        )
        proposed = " ".join(response.response_text.strip().partition("\n")[0].strip(' "„”.:').split())
    except (Exception, SystemExit):  # config loading can exit
        logger.warning("Nominative failed for %r (document %s)", name, document_id, exc_info=True)
        return None
    if proposed == name or not stems_match(name, proposed):
        if proposed != name:
            logger.info("Nominative %r rejected for %r: stems differ", proposed, name)
        return None
    if evidence is not None:
        evidence.update(kind="org_nominative", form=name, prompt_version=prompt.label)
    return proposed
