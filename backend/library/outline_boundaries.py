"""Locate outline topics using quoted evidence, without changing stored documents."""

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from unidecode import unidecode
from library import prompt_templates
from library.default_models import DEFAULT_LLM_MODEL

WINDOW_CHARS = 12_000
WINDOW_OVERLAP = 2_000
TOPICS_PER_CALL = 8
DEFAULT_MODEL = DEFAULT_LLM_MODEL
logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class OutlineBoundaryPreview:
    starts: list[int | None]
    quotes: dict
    prompt_version: str | None


def parse_outline_topics(outline_md: str) -> list[dict]:
    """Read H3 topics and their descriptions, ignoring fenced code blocks."""
    topics = []
    current = None
    fence = None
    for line in (outline_md or "").splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        heading = re.match(r"^### +(.+?)\s*$", line)
        if heading:
            title = re.sub(r"\s+#+$", "", heading[1]).strip()
            current = {"title": title, "description": ""}
            topics.append(current)
        elif re.match(r"^#{1,3}(?:\s|$)", line):
            current = None
        elif current is not None and line.strip():
            current["description"] = (current["description"] + " " + line.strip()).strip()
    return topics


def _normalise(text: str) -> tuple[str, list[int]]:
    """Fold diacritics/whitespace while mapping every output character to its source."""
    chars, offsets = [], []
    for offset, char in enumerate(text):
        for folded in unidecode(char):
            if folded.isspace():
                if not chars or chars[-1] == " ":
                    continue
                folded = " "
            chars.append(folded)
            offsets.append(offset)
    return "".join(chars), offsets


def _matches(text: str, quote: str) -> set[int]:
    def occurrences(haystack, needle):
        return [m.start() for m in re.finditer(r"(?=" + re.escape(needle) + r")", haystack)]

    exact = occurrences(text, quote)
    if exact:
        return set(exact)
    normalised, offsets = _normalise(text)
    needle = _normalise(quote)[0].strip()
    return {offsets[i] for i in occurrences(normalised, needle)} if needle else set()


def validate_anchor_payload(payload: object) -> dict:
    """Validate the persisted v1 wire shape without changing evidence or calling an LLM."""
    required = {"version", "outline_sha256", "anchors"}
    if not isinstance(payload, dict) or set(payload) - {"prompt_version"} != required:
        raise ValueError("outline_anchors must contain version, outline_sha256 and anchors")
    if type(payload["version"]) is not int or payload["version"] != 1:
        raise ValueError("outline_anchors.version must be 1")
    if "prompt_version" in payload and not prompt_templates.is_prompt_label(
        prompt_templates.TASK_OUTLINE_BOUNDARIES, payload["prompt_version"],
    ):
        raise ValueError("outline_anchors.prompt_version must be an outline boundary prompt label")
    digest = payload["outline_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("outline_anchors.outline_sha256 must be a lowercase SHA-256 hex digest")
    anchors = payload["anchors"]
    if not isinstance(anchors, list) or len(anchors) > 40:
        raise ValueError("outline_anchors.anchors must be an array of at most 40 anchors")
    for index, anchor in enumerate(anchors):
        if not isinstance(anchor, dict) or set(anchor) != {"title", "sentence"}:
            raise ValueError(f"outline_anchors.anchors[{index}] must contain title and sentence")
        for key in ("title", "sentence"):
            if not isinstance(anchor[key], str) or not anchor[key].strip():
                raise ValueError(f"outline_anchors.anchors[{index}].{key} must be a non-empty string")
        if "\n" in anchor["title"] or "\r" in anchor["title"]:
            raise ValueError(f"outline_anchors.anchors[{index}].title must be a single line")
        if len(anchor["sentence"]) > 600:
            raise ValueError(f"outline_anchors.anchors[{index}].sentence must be at most 600 characters")
    return payload


def anchors_to_starts(text: str, anchors: list[dict]) -> list[int | None]:
    """Locate unique, ordered quotes in the current (possibly filler-cleaned) text.

    Offsets always refer to the supplied text. Only the quote is filler-cleaned
    on a miss, so step 7 never uses offsets from the original transcript.
    """
    from library.chunk_llm_analysis import remove_speech_fillers

    starts = []
    previous = -1
    for anchor in anchors:
        quote = anchor.get("sentence")
        found = _matches(text, quote) if isinstance(quote, str) and quote.strip() else set()
        if not found and isinstance(quote, str):
            cleaned = remove_speech_fillers(quote)
            if cleaned:
                found = _matches(text, cleaned)
        offset = next(iter(found)) if len(found) == 1 else None
        if offset is not None and offset > previous:
            previous = offset
            starts.append(offset)
        else:
            starts.append(None)
    for index, offset in enumerate(starts):
        if offset is not None:
            starts[index] = 0
            break
    return starts


def build_anchor_payload(text: str, outline_md: str, quotes: dict, *, prompt_version: str | None = None) -> dict:
    """Build v1 evidence from session-model quotes; log every dropped topic.

    Quotes use the locator response shape, with zero-based topic IDs and nullable
    sentences. Missing IDs are treated as uncertain. Stored sentences stay verbatim.
    """
    topics = parse_outline_topics(outline_md)
    if not topics or len(topics) > 40:
        raise ValueError("Outline must contain between 1 and 40 topics")
    if not isinstance(quotes, dict) or set(quotes) != {"starts"} or not isinstance(quotes["starts"], list):
        raise ValueError("Quotes must be an object with a starts array")
    by_id = {}
    for item in quotes["starts"]:
        if not isinstance(item, dict) or set(item) != {"id", "sentence"}:
            raise ValueError("Each quote must contain id and sentence")
        index, sentence = item["id"], item["sentence"]
        if type(index) is not int or not 0 <= index < len(topics) or index in by_id:
            raise ValueError("Quote IDs must be unique topic indices")
        if sentence is not None and (not isinstance(sentence, str) or not sentence.strip() or len(sentence) > 600):
            raise ValueError("Quote sentence must be null or a non-empty string of at most 600 characters")
        by_id[index] = sentence
    candidates = [dict(title=topic["title"], sentence=by_id.get(i)) for i, topic in enumerate(topics)]
    starts = anchors_to_starts(text, candidates)
    retained = []
    for index, (anchor, offset) in enumerate(zip(candidates, starts)):
        if offset is None:
            logger.warning(
                "Dropped outline topic %s (%s): missing, ambiguous or out-of-order quote", index, anchor["title"],
            )
        else:
            retained.append(anchor)
    return validate_anchor_payload({
        "version": 1,
        "outline_sha256": hashlib.sha256(outline_md.encode("utf-8")).hexdigest(),
        "anchors": retained,
        **({"prompt_version": prompt_version} if prompt_version and retained else {}),
    })


def locate_topic_starts(text: str, topics: list[dict], *, llm: Callable | None = None) -> list[int | None]:
    """Return evidence-backed offsets; ambiguous/missing/out-of-order topics are None."""
    return locate_topic_boundaries(text, topics, llm=llm).starts


def locate_topic_boundaries(text: str, topics: list[dict], *, llm: Callable | None = None) -> OutlineBoundaryPreview:
    """Return evidence-backed offsets and the quotes and version used in a preview.

    ``llm`` uses the ai_ask keyword signature and returns an AiResponse or JSON
    string. Every overlapping window is examined, with topics batched to bound
    response size. Invalid JSON raises rather than presenting a partial preview.
    The first retained topic absorbs the introduction (offset zero), only after
    validating the original evidence order. No missing topic is fabricated.
    """
    if not text or not topics:
        return OutlineBoundaryPreview([None] * len(topics), {"starts": []}, None)
    if llm is None:
        from library.ai import ai_ask

        llm = ai_ask
    candidates = [set() for _ in topics]
    quotes = [set() for _ in topics]
    batches = []
    for base in range(0, len(text), WINDOW_CHARS - WINDOW_OVERLAP):
        window = text[base:base + WINDOW_CHARS]
        for batch_start in range(0, len(topics), TOPICS_PER_CALL):
            batch = [dict(topic, id=i) for i, topic in enumerate(topics)
                     if batch_start <= i < batch_start + TOPICS_PER_CALL]
            if len(json.dumps(batch, ensure_ascii=False)) > WINDOW_CHARS:
                raise ValueError("Outline topic batch is too large; shorten descriptions before locating boundaries")
            batches.append((base, window, batch))
        if base + WINDOW_CHARS >= len(text):
            break

    task = prompt_templates.TASK_OUTLINE_BOUNDARIES
    prompts = prompt_templates.render_document_analysis_prompts(
        task, prompt_templates.load_active_prompt(task, task),
        [{"payload": json.dumps({"topics": batch, "transcript": window}, ensure_ascii=False)}
         for _, window, batch in batches],
    )
    for (base, window, batch), prompt in zip(batches, prompts, strict=True):
        response = llm(
            query=prompt.user, model=DEFAULT_MODEL, temperature=0, max_token_count=4096,
            system_prompt=prompt.system, operation=task, prompt_version=prompt.label,
        )
        payload = json.loads(response if isinstance(response, str) else response.response_text)
        if not isinstance(payload, dict) or not isinstance(payload.get("starts"), list):
            raise ValueError("Expected an object with a starts array from the boundary locator")
        allowed = {topic["id"] for topic in batch}
        for item in payload["starts"]:
            if not isinstance(item, dict):
                continue
            index, quote = item.get("id"), item.get("sentence")
            if type(index) is not int or index not in allowed or not isinstance(quote, str) or not quote.strip():
                continue
            offsets = _matches(window, quote)
            if offsets:
                quotes[index].add(quote)
                candidates[index].update(base + offset for offset in offsets)
    starts = []
    previous = -1
    for found in candidates:
        offset = next(iter(found)) if len(found) == 1 else None
        if offset is not None and offset > previous:
            previous = offset
            starts.append(offset)
        else:
            starts.append(None)
    for index, offset in enumerate(starts):
        if offset is not None:
            starts[index] = 0
            break
    evidence = {"starts": [
        {"id": i, "sentence": next(iter(values)) if len(values) == 1 else None}
        for i, values in enumerate(quotes)
    ]}
    return OutlineBoundaryPreview(starts, evidence, prompts[0].label)


def insert_topic_headings(text: str, starts: list[int | None], titles: list[str]) -> str:
    """Insert block-leading H2s, snapping backwards to a line/sentence start.

    Reject colliding snapped boundaries instead of silently creating empty topics.
    Text characters are preserved; only heading blocks are added.
    """
    if len(starts) != len(titles):
        raise ValueError("Each topic offset must have a title")
    boundaries = {0}
    boundaries.update(m.end() for m in re.finditer(r'\n|[.!?]["\)\x27”]*\s+', text))
    pieces, previous = [], 0
    last_boundary = -1
    for offset, title in zip(starts, titles):
        if offset is None:
            continue
        if not 0 <= offset < len(text):
            raise ValueError("Topic offset is outside the transcript")
        if not title.strip() or "\n" in title or "\r" in title:
            raise ValueError("Topic titles must be nonempty single lines")
        snapped = max(boundary for boundary in boundaries if boundary <= offset)
        if snapped <= last_boundary:
            raise ValueError("Topic boundaries collide or are out of order after snapping")
        before = text[previous:snapped]
        # The chapter splitter uses literal double newlines. An odd run would
        # leave a newline before the heading inside its block, hiding the title.
        trailing_newlines = len(before) - len(before.rstrip("\n"))
        separator = "\n" if trailing_newlines % 2 else "\n\n"
        pieces.extend((before, f"{separator}## {title.strip()}\n\n"))
        previous = last_boundary = snapped
    pieces.append(text[previous:])
    return "".join(pieces)


def apply_anchors_as_chapters(text: str, outline_md: str, anchors: object) -> tuple[str, list[str], list[str]]:
    """Turn stored, hash-matching outline anchors into ``##`` chapters of ``text``.

    Returns ``(marked_text, applied_titles, dropped_titles)``. The text keeps every
    character; only heading blocks are added. Raises ``ValueError`` when the anchors
    are invalid, were written for another outline, or fewer than two topics can be
    located, because a single chapter would add nothing.
    """
    payload = validate_anchor_payload(anchors)
    if payload["outline_sha256"] != hashlib.sha256((outline_md or "").encode("utf-8")).hexdigest():
        raise ValueError("Kotwice powstały dla innego spisu treści. Wygeneruj je ponownie.")
    titles = [anchor["title"] for anchor in payload["anchors"]]
    starts = anchors_to_starts(text, payload["anchors"])
    applied = [title for title, start in zip(titles, starts) if start is not None]
    if len(applied) < 2:
        raise ValueError("Nie udało się wskazać co najmniej dwóch początków tematów w transkrypcji.")
    marked = insert_topic_headings(text, starts, titles).lstrip("\n")
    return marked, applied, [title for title, start in zip(titles, starts) if start is None]


def merge_small_chunks(chunks: list[str], min_chars: int = 1000, max_chars: int = 5000) -> list[str]:
    """Merge short chunks backwards (for the first chunk, forwards), keeping headings."""
    if min_chars < 0 or max_chars <= 0:
        raise ValueError("Chunk size limits must be nonnegative, with a positive maximum")
    result = list(chunks)
    index = 0
    while index < len(result):
        if len(result[index]) < min_chars and len(result) > 1:
            left = index - 1 if index else 0
            merged = result[left] + "\n\n" + result[left + 1]
            if len(merged) <= max_chars:
                result[left:left + 2] = [merged]
                index = left
                continue
        index += 1
    return result
