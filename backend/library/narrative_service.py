"""Narrative detection: score a text against a documented set of narratives.

Each narrative becomes one Basal ``noul`` question ("does the text present or
repeat this thesis?"); questions go to Fabryka in batches of
``fabryka_client.MAX_QUESTIONS``. The score is topical match, not intent: a
report that *describes* a narrative scores high as well, so the result is a
signal for human review, never a verdict. See ``imports/narrative_trial.py``.
"""

import json
import logging
from dataclasses import dataclass

from library import fabryka_client, prompt_templates

logger = logging.getLogger(__name__)

PIECE_MAX_CHARS = 1800
# Fabryka rejects a request (state + questions) above 6000 bytes with 422; keep headroom for the envelope.
REQUEST_BUDGET_BYTES = 5600
FIRST_SENTENCE_MAX_CHARS = 260
INSTRUCTIONS_MAX_CHARS = fabryka_client.MAX_INSTRUCTIONS_CHARS


@dataclass(frozen=True)
class NarrativeDef:
    code: str
    title: str
    description: str


def load_seed(path: str) -> tuple[dict, list[NarrativeDef]]:
    """Read a narrative set seed file (``data/narratives/*.json``)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["set"], [NarrativeDef(**n) for n in data["narratives"]]


def question_instructions(narrative: NarrativeDef, template: prompt_templates.ResolvedTemplate | None = None) -> str:
    """The yes/no statement sent to the classifier: title plus the description's first sentence.

    Full descriptions (400-1500 chars each) do not fit 24 questions into Fabryka's 6000-byte
    request limit next to the text, so only the lead sentence is kept.
    """
    first = narrative.description.split(". ")[0].strip()[:FIRST_SENTENCE_MAX_CHARS]
    task = prompt_templates.NARRATIVE_TRIAL
    if template is None:
        template = prompt_templates.load_active_prompt(task, task)
    instruction = _render_question(template, narrative.title, first)
    if template.id is not None and len(instruction) > INSTRUCTIONS_MAX_CHARS:
        raise prompt_templates.TemplateInvalid(f"Instrukcja ma ponad {INSTRUCTIONS_MAX_CHARS} znaków.")
    return instruction[:INSTRUCTIONS_MAX_CHARS]


def _render_question(template, title, first) -> str:
    prompt = prompt_templates.render_document_analysis_prompt(
        prompt_templates.NARRATIVE_TRIAL, template, title=title, first=first,
    )
    return prompt.user


def preview_question(template, *, title, first):
    state = "ą" * PIECE_MAX_CHARS
    instruction = _render_question(template, title, first)
    if len(instruction) > INSTRUCTIONS_MAX_CHARS:
        raise prompt_templates.TemplateInvalid(f"Instrukcja ma ponad {INSTRUCTIONS_MAX_CHARS} znaków.")
    questions = {"example": {"type": "noul", "instructions": instruction}}
    if _request_bytes(state, questions) > REQUEST_BUDGET_BYTES:
        raise prompt_templates.TemplateInvalid("Przykładowe żądanie przekracza limit bajtów.")
    return "Przykładowy fragment tekstu do oceny.", questions


def _prepare_questions(narratives, pieces, template):
    task = prompt_templates.NARRATIVE_TRIAL
    if template is None:
        template = prompt_templates.load_active_prompt(task, task)

    def prepare(selected):
        questions = {
            narrative: {"type": "noul", "instructions": question_instructions(narrative, selected)}
            for narrative in narratives
        }
        if selected.id is not None and pieces:
            largest = max(pieces, key=lambda piece: _request_bytes(piece, {}))
            if any(_request_bytes(largest, {n.code: q}) > REQUEST_BUDGET_BYTES for n, q in questions.items()):
                raise prompt_templates.TemplateInvalid("Żądanie przekracza limit bajtów.")
        return selected.label, questions

    return prompt_templates.render_with_fallback(task, task, template, prepare)


def _request_bytes(piece: str, questions: dict) -> int:
    return len(json.dumps({"model": fabryka_client.DEFAULT_MODEL, "state": piece, "questions": questions},
                          ensure_ascii=False).encode("utf-8"))


def batch_narratives(piece: str, narratives: list[NarrativeDef]) -> list[list[NarrativeDef]]:
    """Greedy batches of at most MAX_QUESTIONS narratives whose request stays within the byte budget."""
    _, questions = _prepare_questions(narratives, [piece], None)
    return _batch_narratives(piece, narratives, questions)


def _batch_narratives(piece, narratives, questions):
    batches: list[list[NarrativeDef]] = []
    current: list[NarrativeDef] = []
    for n in narratives:
        trial = {x.code: questions[x] for x in [*current, n]}
        if current and (len(current) >= fabryka_client.MAX_QUESTIONS or _request_bytes(piece, trial) > REQUEST_BUDGET_BYTES):
            batches.append(current)
            current = []
        current.append(n)
    if current:
        batches.append(current)
    return batches


def split_pieces(text: str, max_chars: int = PIECE_MAX_CHARS) -> list[str]:
    """Split on paragraph boundaries into pieces of at most ``max_chars`` (a longer paragraph is cut)."""
    pieces: list[str] = []
    current = ""
    for para in (text or "").split("\n"):
        para = para.strip()
        if not para:
            continue
        while len(para) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(para[:max_chars])
            para = para[max_chars:]
        if current and len(current) + len(para) + 1 > max_chars:
            pieces.append(current)
            current = ""
        current = f"{current}\n{para}" if current else para
    if current:
        pieces.append(current)
    return pieces


def score_piece(piece: str, narratives: list[NarrativeDef], model: str = fabryka_client.DEFAULT_MODEL) -> dict[str, dict]:
    """Score one text piece against all narratives."""
    version, questions = _prepare_questions(narratives, [piece], None)
    return _score_piece(piece, narratives, model, version, questions)


def _score_piece(piece, narratives, model, version, prepared):
    scores: dict[str, dict] = {}
    for batch in _batch_narratives(piece, narratives, prepared):
        questions = {n.code: prepared[n] for n in batch}
        answers = fabryka_client.decide(piece, questions, model=model, prompt_version=version).get("answers") or {}
        for n in batch:
            answer = answers.get(n.code) or {}
            probability = answer.get("noul")
            if not isinstance(probability, (int, float)) or isinstance(probability, bool) or not 0.0 <= probability <= 1.0:
                raise fabryka_client.FabrykaUnexpectedResponse(f"no probability for {n.code}: {answer!r}")
            scores[n.code] = {"probability": float(probability), "confidence": answer.get("confidence"),
                              "prompt_version": version}
    return scores


def score_text(text: str, narratives: list[NarrativeDef], max_pieces: int = 4,
               model: str = fabryka_client.DEFAULT_MODEL, *,
               template: prompt_templates.ResolvedTemplate | None = None) -> dict[str, dict]:
    """Score a document: each narrative keeps its best-matching piece (``piece`` = 0-based index)."""
    best: dict[str, dict] = {}
    pieces = split_pieces(text)[:max_pieces]
    if not pieces:
        return best
    version, questions = _prepare_questions(narratives, pieces, template)
    for index, piece in enumerate(pieces):
        for code, result in _score_piece(piece, narratives, model, version, questions).items():
            if code not in best or result["probability"] > best[code]["probability"]:
                best[code] = {**result, "piece": index}
    return best
