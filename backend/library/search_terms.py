"""LLM-generated search phrases kept separate from thematic document tags."""

from __future__ import annotations

import re

from library import prompt_templates


TASK = prompt_templates.TASK_SEARCH_TERMS
MAX_TEXT_CHARS = 5000
MAX_TERMS = 6
MAX_TERM_LENGTH = 80


def generate_search_terms(text: str, title: str) -> tuple[list[str], str]:
    """Return retrieval phrases and the label of the prompt that produced them.

    These are retrieval aliases (including synonyms and user intent), not a
    taxonomy.  They are deliberately stored separately from ``Document.tags``.
    """
    from library.article_tagging import _tagging_model
    from library.ai import ai_ask

    prompt = prompt_templates.resolve_search_prompt(
        TASK, TASK, title=title, text=text[:MAX_TEXT_CHARS],
    )
    try:
        response = ai_ask(
            prompt.user, model=_tagging_model(), temperature=0.0, max_token_count=160,
            operation=TASK, prompt_version=prompt.label,
        )
    except Exception:
        return [], prompt.label

    terms: list[str] = []
    seen: set[str] = set()
    for value in re.split(r"[,\n;]", response.response_text):
        term = re.sub(r"^[-*•\d.()\s]+", "", value).strip().strip('"')
        normalized = term.casefold()
        if not term or len(term) > MAX_TERM_LENGTH or normalized in seen:
            continue
        seen.add(normalized)
        terms.append(term)
        if len(terms) == MAX_TERMS:
            break
    return terms, prompt.label
