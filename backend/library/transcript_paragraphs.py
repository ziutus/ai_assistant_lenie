"""LLM-guided paragraph boundaries for timestamped video transcripts.

The model never rewrites transcript content.  It can only choose sentence
boundaries and this module replaces whitespace at accepted boundaries with two
newlines.  This makes the result safe to use before chunk analysis and keeps
the source YouTube chapter headings intact.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from library import prompt_templates
from library.document_analysis_service import DEFAULT_ANALYSIS_MODEL
from library.text_functions import detect_chapters
from library.transcript_chapter_boundaries import resolve_chapter_types

MAX_WINDOW_CHARS = 3_500
MIN_PARAGRAPH_CHARS = 220

# A match begins with any whitespace following the preceding sentence.  This
# lets reconstruction retain every source character except the whitespace
# deliberately replaced by a paragraph separator.
_SENTENCE_RE = re.compile(r".+?(?:[.!?…]+(?=\s|$)|$)", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,2} .+?)(?:\n\n?)(.*)$", re.DOTALL)

_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "transcript_paragraph_boundaries",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "break_after": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                },
            },
            "required": ["break_after"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class ParagraphizeResult:
    text: str
    chapter_count: int
    paragraph_count: int
    model_calls: int
    # Chapters left untouched because their stored type is not TEMAT (advertisement, noise, sources).
    skipped_chapters: int = 0
    prompt_versions: dict[str, str] = field(default_factory=dict)


def _sentences(text: str) -> list[str]:
    return [match.group(0) for match in _SENTENCE_RE.finditer(text) if match.group(0).strip()]


def _windows(sentences: list[str], max_chars: int = MAX_WINDOW_CHARS):
    """Yield non-overlapping sentence windows, preserving their global index."""
    start = 0
    current: list[str] = []
    size = 0
    for index, sentence in enumerate(sentences):
        sentence_size = len(sentence)
        if current and size + sentence_size > max_chars:
            yield start, current
            start = index
            current = []
            size = 0
        current.append(sentence)
        size += sentence_size
    if current:
        yield start, current


def _ask_for_boundaries(
    sentences: list[str], prompt: prompt_templates.ResolvedTemplate, *,
    model: str, document_id: int, analysis_run_id: int | None = None,
) -> set[int]:
    """Return 0-based indices of sentences after which a paragraph may end."""
    from library.ai import ai_ask

    response = ai_ask(
        prompt.user,
        model=model,
        temperature=0.0,
        max_token_count=300,
        system_prompt=prompt.system,
        prompt_version=prompt.label,
        response_format=_RESPONSE_SCHEMA,
        operation="transcript_paragraphization",
        document_id=document_id,
        analysis_run_id=analysis_run_id,
    )
    try:
        payload = json.loads(response.response_text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Model returned invalid paragraph-boundary JSON") from exc
    values = payload.get("break_after", []) if isinstance(payload, dict) else []
    if not isinstance(values, list):
        raise ValueError("Model returned invalid paragraph-boundary list")
    return {value - 1 for value in values if isinstance(value, int) and 1 <= value < len(sentences)}


def _paragraphize_body(
    body: str, *, model: str, document_id: int, analysis_run_id: int | None = None,
    template: prompt_templates.ResolvedTemplate | None = None,
) -> tuple[str, int, int, str | None]:
    sentences = _sentences(body)
    eligible = [
        (start, window) for start, window in _windows(sentences)
        if len(window) >= 2 and sum(len(sentence) for sentence in window) >= MIN_PARAGRAPH_CHARS
    ]
    if not eligible:
        return body, 1 if body.strip() else 0, 0, None

    task = prompt_templates.TASK_PARAGRAPHIZATION
    prompts = prompt_templates.render_document_analysis_prompts(
        task, template or prompt_templates.load_active_prompt(task, task),
        [{"numbered": "\n".join(f"{i}. {sentence.strip()}" for i, sentence in enumerate(window, 1))}
         for _, window in eligible],
    )
    boundaries: set[int] = set()
    for (start, window), prompt in zip(eligible, prompts, strict=True):
        boundaries.update(
            start + index for index in _ask_for_boundaries(
                window, prompt, model=model, document_id=document_id, analysis_run_id=analysis_run_id,
            )
        )
    if not boundaries:
        return body, 1 if body.strip() else 0, len(prompts), None

    pieces: list[str] = []
    for index, sentence in enumerate(sentences):
        if index and index - 1 in boundaries:
            pieces.append("\n\n" + sentence.lstrip())
        else:
            pieces.append(sentence)
    updated = "".join(pieces)
    return updated, len(boundaries) + 1, len(prompts), prompts[0].label if updated != body else None


def paragraphize_transcript(
    text: str, *, document_id: int, model: str = DEFAULT_ANALYSIS_MODEL,
    analysis_run_id: int | None = None, chapter_types=None,
) -> ParagraphizeResult:
    """Add semantic paragraph spacing to each Markdown H1/H2 source chapter.

    ``chapter_types`` is the document's stored ``Document.chapter_types`` (one entry per ``##``
    chapter, as on /ner/:id). A chapter typed anything but TEMAT (advertisement, noise, sources)
    is copied unchanged and costs no model call; without it every chapter is processed.
    Text before the first heading (the "(wstęp)" preamble of ``detect_chapters``) has no heading
    of its own and is split like any other body.
    """
    chapters = detect_chapters(text)
    if not chapters:
        raise ValueError(
            "Transcript has no Markdown chapter headings. "
            "Import source chapter timestamps first, then re-create the transcript."
        )

    # Types are aligned with the "##" sections only; resolve_chapter_types falls back to all-TEMAT when the
    # stored list does not match their count, so a stale list can never skip the wrong chapter.
    types = resolve_chapter_types(text, chapter_types) if chapter_types is not None else None

    task = prompt_templates.TASK_PARAGRAPHIZATION
    template = prompt_templates.load_active_prompt(task, task)
    output: list[str] = []
    versions = {}
    total_paragraphs = 0
    total_calls = 0
    skipped = 0
    headed = 0  # index among the "## " chapters
    for chapter in chapters:
        source = text[chapter["char_start"]:chapter["char_end"]].strip()
        if chapter["level"] == 2 and source.startswith("## "):
            chapter_type = types[headed] if types is not None and headed < len(types) else "TEMAT"
            headed += 1
            if chapter_type != "TEMAT":
                output.append(source)
                skipped += 1
                continue
        match = _HEADING_RE.match(source)
        if not match:
            if source.startswith("#"):
                raise ValueError("Transcript chapter does not start with a Markdown heading")
            # Headless preamble before the first heading: nothing to keep apart from the body.
            body, paragraphs, calls, label = _paragraphize_body(
                source, model=model, document_id=document_id, analysis_run_id=analysis_run_id, template=template,
            )
            output.append(body.strip())
        else:
            body, paragraphs, calls, label = _paragraphize_body(
                match.group(2), model=model, document_id=document_id, analysis_run_id=analysis_run_id,
                template=template,
            )
            output.append(f"{match.group(1)}\n\n{body.strip()}")
        if label:
            versions[str(headed)] = label
        total_paragraphs += paragraphs
        total_calls += calls
    return ParagraphizeResult(
        text="\n\n".join(output).strip(),
        chapter_count=len(chapters),
        paragraph_count=total_paragraphs,
        model_calls=total_calls,
        skipped_chapters=skipped,
        prompt_versions=versions,
    )


def paragraphize_chunk_text(
    text: str, *, document_id: int, model: str = DEFAULT_ANALYSIS_MODEL,
    analysis_run_id: int | None = None,
) -> ParagraphizeResult:
    """Add semantic paragraph spacing to a single chunk body — no chapter heading required.

    Used for the TEMAT-chunk reader fallback (YouTube videos with no source
    chapters — see chunk_review_routes._chunk_based_chapters): each chunk's
    corrected_text is paragraphized independently, in place, rather than
    requiring the whole-document Markdown-chapter structure paragraphize_transcript()
    needs. Same safety guarantee: the model only ever picks sentence
    boundaries, it never rewrites content.
    """
    body, paragraphs, calls, label = _paragraphize_body(
        text, model=model, document_id=document_id, analysis_run_id=analysis_run_id,
    )
    return ParagraphizeResult(
        text=body.strip(), chapter_count=1, paragraph_count=paragraphs, model_calls=calls,
        prompt_versions={"0": label} if label else {},
    )


def paragraphize_chapter(
    text: str, position: int, *, document_id: int, model: str = DEFAULT_ANALYSIS_MODEL,
    analysis_run_id: int | None = None,
) -> ParagraphizeResult:
    """Add paragraph spacing to ONE ``##`` chapter (position as on /ner/:id; 0 = preamble).

    Everything outside that chapter's body is returned byte for byte; the model only
    chooses sentence boundaries, as in ``paragraphize_transcript``.
    """
    from library.transcript_chapter_boundaries import _section_index, parse_sections, render_sections

    sections = parse_sections(text)
    index = _section_index(sections, position, allow_preamble=True)
    section = sections[index]
    body = section.body
    lead = body[:len(body) - len(body.lstrip())]
    trail = body[len(body.rstrip()):]
    new_body, paragraphs, calls, label = _paragraphize_body(
        body.strip(), model=model, document_id=document_id, analysis_run_id=analysis_run_id,
    )
    sections[index] = type(section)(section.heading, f"{lead}{new_body.strip()}{trail}")
    return ParagraphizeResult(
        text=render_sections(sections), chapter_count=1, paragraph_count=paragraphs, model_calls=calls,
        prompt_versions={str(position): label} if label else {},
    )


def apply_paragraphization(document, result: ParagraphizeResult) -> None:
    if result.text == document.text:
        return
    versions = dict(document.segmentation_prompt_versions or {})
    if result.prompt_versions:
        versions["paragraphs"] = {**versions.get("paragraphs", {}), **result.prompt_versions}
    document.text = result.text
    document.set_segmentation_prompt_versions(versions)


def paragraphize_document(document_id: int, *, model: str = DEFAULT_ANALYSIS_MODEL) -> ParagraphizeResult:
    """Run paragraphization and persist one document; used by the API and CLI."""
    from library.db.engine import get_session
    from library.db.models import Document
    from library.document_editing import document_has_embeddings

    session = get_session()
    try:
        document = session.get(Document, document_id)
        if document is None:
            raise LookupError(f"Document {document_id} not found")
        if not (document.text or "").strip():
            raise ValueError("Document has no transcript text")
        if document_has_embeddings(session, document_id):
            raise ValueError("Document has embeddings; reopen it for editing first")
        result = paragraphize_transcript(
            document.text, document_id=document_id, model=model,
            chapter_types=getattr(document, "chapter_types", None),
        )
        apply_paragraphization(document, result)
        session.commit()
        return result
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Add Bielik-selected paragraph breaks to a video transcript")
    parser.add_argument("document_id", type=int)
    parser.add_argument("--model", default=DEFAULT_ANALYSIS_MODEL)
    args = parser.parse_args()
    result = paragraphize_document(args.document_id, model=args.model)
    print(json.dumps({
        "document_id": args.document_id,
        "chapters": result.chapter_count,
        "paragraphs": result.paragraph_count,
        "model_calls": result.model_calls,
        "prompt_versions": result.prompt_versions,
        "text_length": len(result.text),
    }))


if __name__ == "__main__":
    _main()
