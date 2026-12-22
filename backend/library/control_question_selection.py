"""Route document fragments to matching control questions from the database.

The router passes only questions answered by the text to later analyses.
"""

import json
import logging
import re

from sqlalchemy import delete, select

from library import prompt_templates
from library.ai import ai_ask
from library.config_loader import load_config
from library.db.models import ControlQuestion, DocumentControlAnswer
from library.llm_usage.report import usage_report
from library.timeline_events import _chapters_for_document, _complete_array_prefix
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)

PROMPT_TASK = prompt_templates.TASK_CONTROL_QUESTION_SELECTION
DEFAULT_CONTROL_QUESTIONS_MODEL = DEFAULT_LLM_MODEL
MAX_FRAGMENT_CHARS = 8_000
# Keeps the router prompt small even when a document carries many geopolitical tags.
MAX_QUESTIONS_PER_CALL = 40


def load_candidate_questions(session, tags: list[str]) -> list[ControlQuestion]:
    """Active control questions whose tags overlap the document's tags."""
    wanted = {t.strip() for t in tags if t.strip()}
    if not wanted:
        return []
    rows = session.scalars(
        select(ControlQuestion).where(ControlQuestion.active.is_(True)).order_by(ControlQuestion.position),
    ).all()
    matched = [row for row in rows if wanted.intersection((row.tags or "").split(","))]
    return matched[:MAX_QUESTIONS_PER_CALL]


def _numbered_questions(candidates: list[ControlQuestion]) -> str:
    return "\n".join(f"{i}. {q.section_header}" for i, q in enumerate(candidates))


def _parse_selection_response(raw_response: str) -> tuple[list | None, bool]:
    """Parse the JSON array of selected question indices.

    Recovers complete objects from a truncated array (many verbose selections
    can outrun the response token budget) — same approach as
    library/timeline_events.py's _complete_array_prefix(). Returns
    (payload_or_none, invalid_json) — invalid_json is True whenever the raw
    response needed repair, even if recovery succeeded.
    """
    raw = (raw_response or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.IGNORECASE | re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        repaired = _complete_array_prefix(raw)
        try:
            payload = json.loads(repaired) if repaired is not None else None
        except (json.JSONDecodeError, TypeError):
            payload = None
        if payload is None:
            logger.warning("control question router returned invalid JSON that could not be recovered")
            return None, True
        return (payload if isinstance(payload, list) else None), True
    return (payload if isinstance(payload, list) else None), False


def select_fragment(
    fragment: str, candidates: list[ControlQuestion], model: str, *, document_id: int | None = None,
    prompt: prompt_templates.ResolvedTemplate | None = None,
) -> tuple[list[dict], dict]:
    """Make one LLM call selecting which candidate questions this fragment answers.

    Zero candidates short-circuits before any ai_ask() call — this is the
    mechanism that keeps cost at zero for documents with no matching tag.
    """
    if not candidates:
        return [], {"invalid_json": 0, "rejected_invalid": 0, "skipped_no_candidates": 1}

    if prompt is None:
        template = prompt_templates.load_active_prompt(PROMPT_TASK, PROMPT_TASK)
        prompt, = prompt_templates.render_chapter_prompts(
            PROMPT_TASK, template, [{"questions": _numbered_questions(candidates), "fragment": fragment}],
        )
    response = ai_ask(
        prompt.user, model=model, temperature=0.1, max_token_count=3000,
        operation=PROMPT_TASK,
        document_id=document_id, prompt_version=prompt.label,
    )
    payload, invalid_json = _parse_selection_response(response.response_text)
    selections: list[dict] = []
    rejected = 0
    if payload is not None:
        for item in payload:
            if not isinstance(item, dict):
                rejected += 1
                continue
            index = item.get("index")
            answer_summary = str(item.get("answer_summary") or "").strip()
            if not isinstance(index, int) or isinstance(index, bool) or not (0 <= index < len(candidates)) \
                    or not answer_summary:
                rejected += 1
                continue
            question = candidates[index]
            selections.append({
                "question_id": question.id,
                "question_header": question.section_header,
                "tags": question.tags,
                "answer_summary": answer_summary,
                "evidence": str(item.get("evidence") or "").strip() or None,
                "prompt_version": prompt.label,
            })
    return selections, {
        "invalid_json": int(invalid_json),
        "rejected_invalid": rejected,
        "skipped_no_candidates": 0,
        **usage_report(response.usage).as_dict(),
    }


def extract_document_control_answers(
    session, doc, model: str | None = None, *, chapter_position: int | None = None,
) -> dict:
    """Select control-question answers per reader chapter (whole document when it has no chapters)."""
    selected_model = model or load_config().get("CONTROL_QUESTIONS_MODEL") or DEFAULT_CONTROL_QUESTIONS_MODEL
    doc_tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
    candidates = load_candidate_questions(session, doc_tags)

    answers: list[dict] = []
    chapter_reports: list[dict] = []
    if not candidates:
        return {"model": selected_model, "answers": answers, "chapters": chapter_reports}

    chapters = list(_chapters_for_document(doc, chapter_position))
    if not chapters:
        return {"model": selected_model, "answers": answers, "chapters": chapter_reports}
    questions = _numbered_questions(candidates)
    fragments = [chapter["text"][:MAX_FRAGMENT_CHARS] for chapter in chapters]
    template = prompt_templates.load_active_prompt(PROMPT_TASK, PROMPT_TASK)
    prompts = prompt_templates.render_chapter_prompts(
        PROMPT_TASK, template, [{"questions": questions, "fragment": fragment} for fragment in fragments],
    )
    for chapter, fragment, prompt in zip(chapters, fragments, prompts, strict=True):
        selections, report = select_fragment(
            fragment, candidates, selected_model, document_id=getattr(doc, "id", None), prompt=prompt,
        )
        for selection in selections:
            answers.append({"chapter_position": chapter["position"], **selection})
        chapter_reports.append({
            "chapter_position": chapter["position"],
            "chapter_title": chapter["title"],
            "answers": len(selections),
            **report,
        })
    return {"model": selected_model, "answers": answers, "chapters": chapter_reports}


def refresh_document_control_answers(
    session, doc, model: str | None = None, *, chapter_position: int | None = None,
) -> dict:
    """Replace stored control-question answers for a document, or one explicitly selected chapter."""
    result = extract_document_control_answers(session, doc, model, chapter_position=chapter_position)
    statement = delete(DocumentControlAnswer).where(DocumentControlAnswer.document_id == doc.id)
    if chapter_position is not None:
        statement = statement.where(DocumentControlAnswer.chapter_position == chapter_position)
    session.execute(statement)
    rows = [
        DocumentControlAnswer(document_id=doc.id, **answer)
        for answer in result["answers"]
    ]
    session.add_all(rows)
    result["rows"] = rows
    logger.info("control questions doc=%s: %d answers", doc.id, len(rows))
    return result
