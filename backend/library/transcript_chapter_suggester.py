"""Sentence-index chapter proposals; transcript content never passes through generation."""

import hashlib
import json
import math
import re

from library import app_settings, llm_model_registry, prompt_templates
from library.entity_description_batch import _sum_usage, supports_structured_output
from library.event_description import usage_summary
from library.transcript_chapter_boundaries import (
    Section, _sentence_spans, parse_sections, render_sections, split_chapter,
)

TASK = "transcript_chapters"
SETTING_KEY = "transcript_chapters_model"


def default_model(session):
    saved = app_settings.get_setting(session, SETTING_KEY)
    if isinstance(saved, str) and llm_model_registry.is_selectable(saved, TASK):
        return saved
    ids = [item["id"] for item in llm_model_registry.selectable_models(TASK) if item["available"]]
    preferred = "openrouter/mistralai/mistral-small-3.2-24b-instruct"
    if preferred in ids:
        return preferred
    # Direct Mistral has no enable flag of its own: only a person picks it, never a fallback.
    ids = [item for item in ids if not item.startswith("mistral/")]
    return next((item for item in ids if "bielik" not in item.lower()), ids[0] if ids else None)


def sentences(text):
    return [text[start:end].strip() for start, end in _sentence_spans(text)]


def clean_chapters(values, sentence_count):
    result = []
    if not isinstance(values, list):
        return result
    for value in values:
        if not isinstance(value, dict):
            continue
        start, title = value.get("start_sentence"), value.get("title")
        if type(start) is not int or not 0 <= start < sentence_count or not isinstance(title, str):
            continue
        title = " ".join(title.split()).lstrip("# ")[:200].strip()
        if not title or (result and start <= result[-1]["start_sentence"]):
            continue
        result.append({"start_sentence": start, "title": title})
    if result:
        result[0]["start_sentence"] = 0
    return result[:20]


def windows(items, context_length):
    # Reserve 30% for instructions and output; include numbering in the estimate.
    budget = int(context_length * 0.7 * 3)
    result = []
    start = 0
    while start < len(items):
        end, size = start, 0
        while end < len(items):
            width = len(items[end]) + len(str(end)) + 4
            if size + width > budget:
                break
            size += width
            end += 1
        if end == start:
            raise ValueError("sentence_exceeds_context")
        result.append((start, items[start:end]))
        if end == len(items):
            break
        start = max(start + 1, end - 2)
    return result


def candidates(text, details, items=None):
    # Pass `items` when planning for many models: splitting a long transcript once, not per model.
    items = sentences(text) if items is None else items
    context = details.get("context_length")
    count = None
    if isinstance(context, int) and context > 0:
        try:
            count = len(windows(items, context))
        except ValueError:
            count = None
    return {"sentence_count": len(items), "char_count": len(text), "word_count": len(text.split()),
            "estimated_tokens": math.ceil(sum(len(s) + len(str(i)) + 4 for i, s in enumerate(items)) / 3),
            "fits_single_call": count == 1 if count is not None else None, "model_calls": count}


def text_sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_answer(raw):
    if not isinstance(raw, str):
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value.get("chapters") if isinstance(value, dict) else None


def response_schema():
    return {"type": "json_schema", "json_schema": {"name": "transcript_chapters", "strict": True, "schema": {
        "type": "object", "properties": {"chapters": {"type": "array", "items": {
            "type": "object", "properties": {"start_sentence": {"type": "integer"}, "title": {"type": "string"}},
            "required": ["start_sentence", "title"], "additionalProperties": False,
        }}}, "required": ["chapters"], "additionalProperties": False,
    }}}


def suggest_chapters(text, *, model, document_id):
    from library.ai import ai_ask

    details = llm_model_registry.model_details(model, TASK) or {}
    context = details.get("context_length")
    if not isinstance(context, int) or context <= 0:
        return {"status": "error", "error_code": "unknown_context_length"}
    items, calls, proposed = sentences(text), [], []
    try:
        batches = windows(items, context)
        task = prompt_templates.TASK_TRANSCRIPT_CHAPTERS
        variables = [
            {
                "target": min(15, max(5, math.ceil(sum(map(len, batch)) / 7000))),
                "offset": offset,
                "numbered": "\n".join(f"[{offset + i}] {sentence}" for i, sentence in enumerate(batch)),
            }
            for offset, batch in batches
        ]
        prompts = prompt_templates.render_document_analysis_prompts(
            task, prompt_templates.load_active_prompt(task, task), variables,
        ) if variables else []
        for (offset, batch), prompt in zip(batches, prompts, strict=True):
            response = ai_ask(
                prompt.user, model=model, temperature=0.0,
                max_token_count=min(2000, max(1, int(context * 0.2)), details.get("max_output_tokens") or 2000),
                system_prompt=prompt.system, prompt_version=prompt.label,
                response_format=response_schema() if supports_structured_output(model) else None,
                operation=task, document_id=document_id,
            )
            calls.append(usage_summary(response))
            raw = parse_answer(response.response_text)
            local = []
            if isinstance(raw, list):
                local = [dict(value, start_sentence=value["start_sentence"] - offset) for value in raw
                         if isinstance(value, dict) and type(value.get("start_sentence")) is int]
            cleaned = clean_chapters(local, len(batch))
            if not cleaned:
                raise ValueError("unusable_answer")
            for value in cleaned:
                start = value["start_sentence"] + offset
                if not proposed or start > proposed[-1]["start_sentence"] + 1:
                    proposed.append(dict(value, start_sentence=start))
        chapters = clean_chapters(proposed, len(items))
        if not chapters:
            raise ValueError("unusable_answer")
    except ValueError as exc:
        return {"status": "error", "error_code": str(exc), "model_calls": len(calls), "usage": _sum_usage(calls)}
    label = prompts[0].label
    text_hash = text_sha256(text)
    return {
        "status": "ok",
        "chapters": [
            dict(c, preview=items[c["start_sentence"]][:160], proposal_sha256=proposal_sha256(text_hash, label, c))
            for c in chapters
        ],
        "model": model, "model_calls": len(calls), "usage": _sum_usage(calls),
        "text_sha256": text_hash, "prompt_version": label,
    }


def proposal_sha256(text_hash, label, chapter):
    """Fingerprint the proposed fields so edited or rebased proposals lose attribution."""
    return text_sha256(json.dumps([text_hash, label, chapter["start_sentence"], chapter["title"]], ensure_ascii=False))


def applied_prompt_versions(text, submitted, label):
    task = prompt_templates.TASK_TRANSCRIPT_CHAPTERS
    if not prompt_templates.is_prompt_label(task, label):
        return {}
    text_hash = text_sha256(text)
    unchanged = {
        item.get("proposal_sha256") for item in submitted
        if isinstance(item, dict) and isinstance(item.get("proposal_sha256"), str)
    }
    return {
        str(position): label
        for position, chapter in enumerate(clean_chapters(submitted, len(sentences(text))), 1)
        if proposal_sha256(text_hash, label, chapter) in unchanged
    }


def apply_chapters(text, chapters):
    if any(section.heading for section in parse_sections(text)):
        raise ValueError("Transkrypcja ma już nagłówki rozdziałów.")
    cleaned = clean_chapters(chapters, len(sentences(text)))
    if not cleaned:
        raise ValueError("Brak prawidłowych rozdziałów.")
    result = render_sections([Section("## " + cleaned[0]["title"], "\n\n" + text)])
    # Descending splits keep all remaining global sentence indexes in chapter 1.
    for chapter in reversed(cleaned[1:]):
        result = split_chapter(result, 1, chapter["start_sentence"] + 1, chapter["title"])
    assert re.sub(r"\s", "", text) == re.sub(r"\s", "", "".join(s.body for s in parse_sections(result)))
    return result
