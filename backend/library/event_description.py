"""LLM-written description of an event entity, grounded in the sentences that mention it.

A reviewer adds an event by hand ("Galanbard 2026") and asks for a description: the sentences of
the document that mention it go to the tagging model (Bielik by default), which may use nothing
else. The result is only a proposal; the REST layer stores it after the reviewer approves it.
"""

import logging
import re

from library.prompt_templates import resolve_document_analysis_prompt
logger = logging.getLogger(__name__)

NO_DESCRIPTION = "BRAK"
MAX_SENTENCES = 4
MAX_SENTENCE_CHARS = 600
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def context_sentences(text: str, forms: list[str], limit: int = MAX_SENTENCES) -> list[str]:
    """Sentences of ``text`` that contain any of ``forms`` (case-insensitive), in text order."""
    needles = [form.strip().casefold() for form in forms if form and form.strip()]
    if not text or not needles:
        return []
    found: list[str] = []
    sentences = _SENTENCE_END.split(text.replace("\n", " "))
    for index, sentence in enumerate(sentences):
        folded = sentence.casefold()
        if any(needle in folded for needle in needles):
            cleaned = sentence.strip()
            # Speech-to-text often ends a sentence early: "...Galanbard 2026. wymierzone w ..." — the
            # continuation starts in lower case and belongs to the same statement.
            following = sentences[index + 1].strip() if index + 1 < len(sentences) else ""
            if following and following[0].islower():
                cleaned = f"{cleaned} {following}"
            cleaned = cleaned[:MAX_SENTENCE_CHARS]
            if cleaned and cleaned not in found:
                found.append(cleaned)
        if len(found) >= limit:
            break
    return found


def describe_event(name: str, sentences: list[str], title: str = "", *, provenance: dict | None = None) -> str | None:
    """One or two Polish sentences describing the event, or None when the text does not say enough."""
    from library.ai import ai_ask
    from library.article_tagging import _tagging_model

    if not sentences:
        return None
    fragments = "\n".join(f"- {sentence}" for sentence in sentences)
    prompt = resolve_document_analysis_prompt("event_description", name=name, no_description=NO_DESCRIPTION, title=title, sentences=fragments)
    try:
        response = ai_ask(prompt.user, model=_tagging_model(), temperature=0.0, max_token_count=200,
                          operation="event_description", prompt_version=prompt.label, store_payload=False)
    except Exception:
        logger.exception("Event description for %r failed", name)
        return None
    description = (response.response_text or "").strip()
    if not description or description.upper().startswith(NO_DESCRIPTION):
        return None
    if provenance is not None:
        provenance["description"] = prompt.label
    return description


MAX_CHAPTER_CHARS = 3500
MAX_CUSTOM_PROMPT_CHARS = 16000


def best_chapter(text: str, forms: list[str]) -> tuple[str, str] | None:
    """(title, body) of the chapter that mentions ``forms`` most often, or None when none does.

    Chapters are the ``##`` sections of the document (transcript_chapter_boundaries); a document
    without headings counts as one chapter with an empty title.
    """
    from library.transcript_chapter_boundaries import parse_sections

    needles = [form.strip().casefold() for form in forms if form and form.strip()]
    if not text or not needles:
        return None
    best: tuple[int, str, str] | None = None
    for section in parse_sections(text):
        body = section.body.strip()
        folded = body.casefold()
        mentions = sum(folded.count(needle) for needle in needles)
        if mentions and (best is None or mentions > best[0]):
            best = (mentions, section.heading[3:].strip() if section.heading else "", body)
    return (best[1], best[2]) if best else None


def resolve_organization_prompt(name: str, chapter_title: str, chapter_text: str, title: str = ""):
    """The exact prompt sent to the model; the chapter is capped at ``MAX_CHAPTER_CHARS``."""
    return resolve_document_analysis_prompt(
        "organization_description", name=name, no_description=NO_DESCRIPTION, title=title,
        chapter_title=chapter_title, text=chapter_text[:MAX_CHAPTER_CHARS],
    )


def build_organization_prompt(name: str, chapter_title: str, chapter_text: str, title: str = "") -> str:
    return resolve_organization_prompt(name, chapter_title, chapter_text, title).user


def organization_prompt_version(prompt: str) -> str:
    from hashlib import sha256

    return "organization_description-custom-" + sha256(prompt.encode("utf-8")).hexdigest()[:32]


def run_organization_description(prompt: str, model: str | None = None, *, prompt_version: str | None = None) -> dict:
    """Send ``prompt`` to ``model`` (default: the tagging model) and classify the outcome.

    ``status`` is ``ok``, ``insufficient_context`` (the model answered BRAK or nothing) or ``error``
    (the call failed — kept apart from BRAK so a broken model is not mistaken for thin source text).
    The prompt is never logged.
    """
    import time

    from library.ai import ai_ask
    from library.article_tagging import _tagging_model

    model = model or _tagging_model()
    prompt_version = prompt_version or organization_prompt_version(prompt)
    started = time.monotonic()
    try:
        response = ai_ask(prompt, model=model, temperature=0.0, max_token_count=200,
                          operation="organization_description", prompt_version=prompt_version, store_payload=False)
    except Exception as exc:
        logger.error("Organization description failed with model %s: %s", model, type(exc).__name__)
        return {"status": "error", "description": None, "model": model, "error_code": type(exc).__name__,
                "latency_ms": int((time.monotonic() - started) * 1000)}
    latency_ms = int((time.monotonic() - started) * 1000)
    description = (response.response_text or "").strip()
    outcome = {"model": model, "prompt_version": prompt_version, "latency_ms": latency_ms, **_usage_summary(response)}
    if not description or description.upper().startswith(NO_DESCRIPTION):
        return {"status": "insufficient_context", "description": None, **outcome}
    return {"status": "ok", "description": description, **outcome}


def _usage_summary(response) -> dict:
    """Tokens and cost of one call; ``None`` (never 0) where the usage record does not know them."""
    usage = getattr(response, "usage", None)
    cost = getattr(usage, "cost", None)
    total = getattr(cost, "total_cost", None)
    return {
        "tokens": getattr(usage, "total_tokens", None),
        "cost": str(total) if total is not None else None,
        "currency": getattr(cost, "currency", None) if total is not None else None,
    }


usage_summary = _usage_summary


def describe_organization(name: str, chapter_title: str, chapter_text: str, title: str = "") -> str | None:
    """One or two Polish sentences saying what the organization is, or None when nothing usable came back."""
    if not chapter_text.strip():
        return None
    prompt = resolve_organization_prompt(name, chapter_title, chapter_text, title)
    return run_organization_description(prompt.user, prompt_version=prompt.label)["description"]
