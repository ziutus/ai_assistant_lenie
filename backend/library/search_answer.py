"""Generate a cited answer from documents selected in search."""

import json
import re

from sqlalchemy import select

from library import prompt_templates
from library.ai import ai_ask
from library.db.models import Document
from library.default_models import BIELIK_MODEL
from library.entity_description_batch import supports_structured_output
from library.llm_model_registry import is_selectable, selectable_models
from library.llm_model_store import get_models

TASK = prompt_templates.TASK_SEARCH_ANSWER
MAX_SOURCES = 5
MAX_QUESTION_LENGTH = 2000
MAX_SOURCE_CHARS = 6000
MAX_PARAGRAPHS = 5
MAX_PARAGRAPH_CHARS = 450


_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "cited_answer",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "paragraphs": {
                    "type": "array",
                    "maxItems": MAX_PARAGRAPHS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "maxLength": MAX_PARAGRAPH_CHARS},
                            "source_ids": {"type": "array", "items": {"type": "integer"},
                                           "minItems": 1, "maxItems": MAX_SOURCES},
                        },
                        "required": ["text", "source_ids"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["paragraphs"],
            "additionalProperties": False,
        },
    },
}


class AnswerError(Exception):
    pass


class ModelUnavailable(AnswerError):
    pass


class NoSourceText(AnswerError):
    pass


class InvalidAnswer(AnswerError):
    pass


def model_options() -> dict:
    models = selectable_models(TASK)
    available = [item["id"] for item in models if item["available"]]
    return {
        "default_model": BIELIK_MODEL if BIELIK_MODEL in available else next(iter(available), None),
        "models": models,
        "max_sources": MAX_SOURCES,
    }


def _excerpt(text: str, question: str) -> str:
    if len(text) <= MAX_SOURCE_CHARS:
        return text
    terms = set(re.findall(r"[^\W\d_]{4,}", question.casefold()))
    # Keep nearby sentences together, including on pages with no paragraph breaks.
    blocks = [part for paragraph in re.split(r"\n\s*\n", text)
              for part in re.findall(r".{1,1500}(?:\s|$)|\S{1,1500}", paragraph, flags=re.DOTALL)]
    if not blocks:
        return text[:MAX_SOURCE_CHARS]
    ranked = sorted(range(1, len(blocks)), key=lambda index: (
        -sum(term in blocks[index].casefold() for term in terms), index,
    ))
    selected = [0]
    remaining = MAX_SOURCE_CHARS - len(blocks[0])
    for index in ranked:
        size = len(blocks[index]) + 5
        if size <= remaining:
            selected.append(index)
            remaining -= size
    return "\n[…]\n".join(blocks[index].strip() for index in sorted(selected))


def _paragraphs(raw: str, allowed_ids: set[int]) -> list[dict]:
    try:
        raw = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", raw.strip(), flags=re.IGNORECASE)
        value = json.loads(raw)
        paragraphs = value["paragraphs"]
        if not isinstance(paragraphs, list) or len(paragraphs) > MAX_PARAGRAPHS:
            raise ValueError
        result = []
        for paragraph in paragraphs:
            body, ids = paragraph["text"], paragraph["source_ids"]
            if not isinstance(body, str) or not body.strip() or not isinstance(ids, list) or not ids:
                raise ValueError
            if any(type(source_id) is not int or source_id not in allowed_ids for source_id in ids):
                raise ValueError
            result.append({"text": body.strip(), "source_ids": list(dict.fromkeys(ids))})
        return result
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise InvalidAnswer from exc


def prompt_material(question: str, sources: list[dict]) -> str:
    return json.dumps({"sources": sources, "question": question}, ensure_ascii=False)


def answer(session, question: str, document_ids: list[int], model: str) -> dict:
    if not is_selectable(model, TASK):
        raise ModelUnavailable
    entry = next((item for item in get_models() if item.model_id == model), None)
    external = entry is None or entry.external or entry.provider == "openrouter"
    rows = session.execute(select(
        Document.id, Document.title, Document.is_private, Document.text, Document.text_md, Document.text_raw,
    ).where(Document.id.in_(document_ids)))
    docs = {doc.id: doc for doc in rows}
    sources = []
    skipped = []
    for doc_id in document_ids:
        doc = docs.get(doc_id)
        if doc is None or (external and doc.is_private):
            skipped.append(doc_id)
            continue
        body = next((field.strip() for field in (doc.text, doc.text_md, doc.text_raw) if field and field.strip()), "")
        if not body:
            skipped.append(doc_id)
            continue
        sources.append({"id": doc.id, "title": doc.title or f"Dokument {doc.id}", "text": _excerpt(body, question)})
    if not sources:
        raise NoSourceText

    numbered_sources = {index: source for index, source in enumerate(sources, start=1)}
    material = [dict(source, id=index) for index, source in numbered_sources.items()]
    prompt = prompt_templates.resolve_search_prompt(TASK, TASK, material=prompt_material(question, material))
    response = ai_ask(
        prompt.user, model=model, system_prompt=prompt.system, temperature=0.1, max_token_count=2000,
        response_format=_RESPONSE_SCHEMA if supports_structured_output(model) else None,
        operation=TASK, prompt_version=prompt.label, store_payload=False,
    )
    paragraphs = _paragraphs(response.response_text, set(numbered_sources))
    for paragraph in paragraphs:
        paragraph["source_ids"] = [numbered_sources[number]["id"] for number in paragraph["source_ids"]]
    return {
        "model": model,
        "paragraphs": paragraphs,
        "sources": [{"id": source["id"], "title": source["title"]} for source in sources],
        "skipped_source_ids": skipped,
        "prompt_version": prompt.label,
    }
