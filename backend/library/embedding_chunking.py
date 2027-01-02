"""Splitting document text into the fragments that get embedded, per index version.

``document_embeddings.index_version`` says which splitter produced a row:

* 1 — ``md_split_for_emb`` (splits only, never merges);
* 2 — sentences packed to about 1200 characters, noise removed, the document
  title and section put into the embedded text but not into the stored one.

``EMBEDDING_INDEX_VERSION`` (default 1) selects the version that writers
produce and search reads. See docs/embedding-quality-review.md.
"""

import logging
import re
from dataclasses import dataclass

from library.config_loader import load_config
from library.lenie_markdown import md_remove_markdown, md_split_for_emb

logger = logging.getLogger(__name__)

INDEX_VERSION_LEGACY = 1
INDEX_VERSION_PACKED = 2
INDEX_VERSIONS = (INDEX_VERSION_LEGACY, INDEX_VERSION_PACKED)

TARGET_CHARS = 1200
MAX_CHARS = 1600
SHORT_TAIL_CHARS = 300
MIN_FRAGMENT_CHARS = 50
_CONTEXT_CHARS = 200


@dataclass(frozen=True)
class Fragment:
    text: str  # stored in document_embeddings.text and shown in search results
    embed_text: str  # sent to the embedding model


def active_index_version() -> int:
    """The index version from ``EMBEDDING_INDEX_VERSION``; 1 when unset or invalid."""
    try:
        raw = load_config().get("EMBEDDING_INDEX_VERSION")
    except (SystemExit, Exception):
        return INDEX_VERSION_LEGACY
    if raw is None or str(raw).strip() == "":
        return INDEX_VERSION_LEGACY
    value = str(raw).strip()
    if value not in {str(v) for v in INDEX_VERSIONS}:
        logger.error("Invalid EMBEDDING_INDEX_VERSION %r, using %d", raw, INDEX_VERSION_LEGACY)
        return INDEX_VERSION_LEGACY
    return int(value)


def fragments(text: str, *, version: int, title: str | None = None, topic: str | None = None,
              keep_headings: bool = False) -> list[Fragment]:
    """Split one text (a whole document or ONE chunk) for the given index version.

    ``keep_headings`` is the last resort of version 2 for a whole document: a
    heading without a body is dropped, so a note made of headings and links
    would get nothing. When nothing else survives, heading lines count as text.
    Pass it only when ``text`` is the whole document; for several parts use
    ``fragments_per_part``.
    """
    if version == INDEX_VERSION_LEGACY:
        return [
            Fragment(cleaned, cleaned)
            for part in md_split_for_emb(text)
            if (cleaned := md_remove_markdown(part).strip())
        ]
    if version != INDEX_VERSION_PACKED:
        raise ValueError(f"Unknown embedding index version: {version}")
    cleaned = clean_text(text)
    result = _packed_fragments(_sections(cleaned), title, topic)
    if not result and keep_headings:
        lines = [line for raw in cleaned.split("\n") if (line := raw.strip().lstrip("#>").strip())]
        result = _packed_fragments([(None, ["\n".join(lines)])], title, topic)
    return result


def fragments_per_part(parts: list[tuple[str, str | None]], *, version: int,
                       title: str | None = None) -> list[list[Fragment]]:
    """Fragments of each (text, topic) part of ONE document.

    Headings are kept as text only when no part of the document yields anything.
    """
    result = [fragments(text, version=version, title=title, topic=topic) for text, topic in parts]
    if not any(result):
        result = [fragments(text, version=version, title=title, topic=topic, keep_headings=True)
                  for text, topic in parts]
    return result


def _packed_fragments(sections: list[tuple[str | None, list[str]]], title: str | None,
                      topic: str | None) -> list[Fragment]:
    result = []
    for heading, body in _merge_short(_pack_sections(sections)):
        if len(body) < MIN_FRAGMENT_CHARS:
            continue
        context = [c.strip()[:_CONTEXT_CHARS] for c in (title, topic or heading) if c and c.strip()]
        result.append(Fragment(body, "\n".join(context) + "\n\n" + body if context else body))
    return result


# --- cleaning ---------------------------------------------------------------

_URL_TARGET = r"\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"]*\")?\)"
_IMAGE_RE = re.compile(r"!\[[^\]]*\]" + _URL_TARGET)
_LINK_RE = re.compile(r"\[((?:[^\[\]]|\[[^\]]*\])*)\]" + _URL_TARGET)
_MARKER_RE = re.compile(r"picture\[\d+\]:[^\n]*|\[(?:link|img)\d+\]:?|\blink\[\d+\]:")
_BARE_URL_RE = re.compile(r"<?(?:https?://|www\.)[^\s<>]*[^\s<>.,;:!?)\]]>?")
_NOISE_RE = re.compile(
    r"\[(?:muzyka|oklaski|śmiech|brawa|music|applause|laughter)\]|>>|\*\*|__", re.IGNORECASE)
_PROMO_LINE_RE = re.compile(
    r"^[\s>*_-]*(?:(?:prze)?czytaj (?:też|także|również|więcej)|zobacz (?:też|także|również)"
    r"|warto przeczytać|może cię zainteresować)\b[^\n]*$",
    re.IGNORECASE | re.MULTILINE,
)


def clean_text(text: str) -> str:
    """Remove URLs, link/image markers, transcript markers and "read also" lines."""
    text = (text or "").replace("\r\n", "\n").replace("\xa0", " ")
    text = _IMAGE_RE.sub(" ", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _MARKER_RE.sub(" ", text)
    text = _BARE_URL_RE.sub(" ", text)
    text = _NOISE_RE.sub(" ", text)
    text = _PROMO_LINE_RE.sub("", text)
    return re.sub(r"[ \t]+", " ", text)


# --- sections and sentences --------------------------------------------------

_HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$")
_LIST_ITEM_RE = re.compile(r"^(?:[-*+•|]|\d{1,3}[.)])\s")


def _sections(text: str) -> list[tuple[str | None, list[str]]]:
    """(heading, blocks) per Markdown section; wrapped lines are joined into one block.

    Headings without a body are carried to the next section, so their words stay
    in its context.
    """
    sections: list[tuple[str | None, list[str]]] = []
    heading: str | None = None
    blocks: list[str] = []
    current: list[str] = []

    def end_block() -> None:
        if current:
            blocks.append(" ".join(current))
            current.clear()

    for raw in text.split("\n"):
        line = raw.strip().lstrip(">").strip()
        match = _HEADING_RE.match(line)
        if match:
            end_block()
            title = match.group(1).strip().rstrip("#").strip()
            if blocks:
                sections.append((heading, blocks))
                heading, blocks = title, []
            else:
                heading = f"{heading} — {title}" if heading else title
            continue
        if not line:
            end_block()
            continue
        if current and (_LIST_ITEM_RE.match(line) or current[-1].endswith((".", "!", "?", "…", ":"))):
            end_block()
        current.append(line)
    end_block()
    if blocks:
        sections.append((heading, blocks))
    return sections


_ABBREVIATIONS = frozenset((
    "al art bp cd cdn dot dr św gen godz im inż jr kpt ks m.in mec mgr min mjr np o.o ok pl płk por poz prof "
    "r ros s.a sen str św tj tzn tzw tys ul ust ww wg zob zł mln mld ang niem fr łac red sp płn płd wsch zach "
    "vs mr mrs ms sgt lt col gov rep"
).split())
_BOUNDARY_RE = re.compile(r"[.!?…]+[\"”»’')\]]*\s+")
_ROMAN_RE = re.compile(r"^[IVXLC]+\b")


def split_sentences(block: str) -> list[str]:
    """Split one block into sentences, keeping punctuation.

    No split after abbreviations and initials, before a lowercase letter
    (ordinals: "lat 90. minęło"), before a Roman numeral after a number, or
    after a bare list number.
    """
    sentences = []
    start = 0
    for match in _BOUNDARY_RE.finditer(block):
        following = block[match.end():]
        if not following or following[0].islower():
            continue
        if match.group().startswith(".") and not match.group().startswith(".."):
            before = block[start:match.start()]
            words = before.split()
            token = words[-1].lstrip("(\"„«'") if words else ""
            if token.lower() in _ABBREVIATIONS or (len(token) == 1 and token.isupper()):
                continue
            if token.isdigit() and (len(words) == 1 or _ROMAN_RE.match(following)):
                continue
        sentences.append(block[start:match.end()].strip())
        start = match.end()
    tail = block[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _units(blocks: list[str]) -> list[str]:
    units = []
    for block in blocks:
        for sentence in split_sentences(block):
            while len(sentence) > MAX_CHARS:
                cut = sentence.rfind(" ", 0, MAX_CHARS + 1)
                cut = cut if cut > 0 else MAX_CHARS
                units.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if sentence:
                units.append(sentence)
    return units


def _pack_sections(sections: list[tuple[str | None, list[str]]]) -> list[tuple[str | None, str]]:
    packed = []
    for heading, blocks in sections:
        buffer = ""
        for unit in _units(blocks):
            if buffer and len(buffer) + 1 + len(unit) > TARGET_CHARS:
                packed.append((heading, buffer))
                buffer = unit
            else:
                buffer = f"{buffer} {unit}" if buffer else unit
        if buffer:
            packed.append((heading, buffer))
    return packed


def _merge_short(packed: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
    """Join a short fragment (or short section) with its predecessor when it fits."""
    merged: list[tuple[str | None, str]] = []
    for heading, body in packed:
        if merged:
            previous_heading, previous = merged[-1]
            if min(len(previous), len(body)) < SHORT_TAIL_CHARS:
                # A section heading swallowed by the merge stays readable in the text.
                if heading and heading != previous_heading:
                    body_with_heading = f"{heading.rstrip('.')}. {body}"
                else:
                    body_with_heading = body
                if len(previous) + 1 + len(body_with_heading) <= MAX_CHARS:
                    merged[-1] = (previous_heading, f"{previous}\n{body_with_heading}")
                    continue
        merged.append((heading, body))
    return merged
