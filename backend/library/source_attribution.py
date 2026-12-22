"""How a cited information source is attributed: anonymous, official, a leaked document or not stated.

"Pentagon twierdzi" can mean a press release or "an anonymous Pentagon official". The word alone does not tell, the
sentence around it does. Rules decide what they can (no network, no LLM); the few sentences where an institution
"says" something with no marker go to one cheap LLM call (``classify_undecided_with_llm``), whose answers are
validated before they count.

The result per source is a count of mentions by label plus the dominant label; a reviewer can override it
(``attribution_method = 'manual'``), and a refresh never touches a manual value.
"""

import json
import logging
import re

logger = logging.getLogger(__name__)

ANONYMOUS = "anonymous"
OFFICIAL = "official"
LEAKED_DOCUMENT = "leaked_document"
UNSPECIFIED = "unspecified"
ATTRIBUTIONS = (ANONYMOUS, OFFICIAL, LEAKED_DOCUMENT, UNSPECIFIED)
# Wins a tie: the label that warns the reader the most comes first.
_PRIORITY = (ANONYMOUS, LEAKED_DOCUMENT, OFFICIAL)

# Roles of a link that can carry an attribution (a publisher or a reprint does not "say" anything).
ATTRIBUTABLE_ROLES = ("cited", "original_reporting", "data_source")

# A marker counts only when it stands this close to the source's name; otherwise it belongs to someone else.
PROXIMITY_CHARS = 100
MAX_LLM_ITEMS = 30
MIN_LLM_CONFIDENCE = 60

_ANON = re.compile(
    r"anonimow\w*|nieoficjaln\w*|nieujawnion\w*|na\s+warunkach\s+anonimowo\w*|"
    r"(?:osob\w+|źródł\w+|urzędni\w+|przedstawicie\w+)\s+(?:zbliżon\w+|zaznajomion\w+|zorientowan\w+)|"
    r"według\s+(?:dwóch\s+|trzech\s+|kilku\s+)?źródeł|"
    r"prosi\w*\s+o\s+anonimowo\w*",
    re.IGNORECASE,
)
_LEAK = re.compile(
    r"przeciek\w*|wyciek\w*|notatk\w+\s+jest\s+niepodpisan\w*|"
    r"dotar\w+\s+do\s+(?:notatk|dokument|memo)\w*|"
    r"zdoby\w+\s+(?:i\s+opublikowa\w+\s+)?(?:notatk|dokument|memo)\w*|"
    r"(?:notatk|dokument|memo)\w*\s+(?:zdoby\w+|do\s+której\s+dotar\w+)",
    re.IGNORECASE,
)
_OFFICIAL = re.compile(
    r"(?<!nie)oficjaln\w*|oświadczeni\w*|komunikat\w*|rzecznik\w*|konferencj\w+\s+prasow\w+|"
    r"w\s+mediach\s+społecznościowych|wpis\w*|stanowisk\w+\s+(?:resortu|ministerstwa|rządu)",
    re.IGNORECASE,
)
_RULES = ((ANONYMOUS, _ANON), (LEAKED_DOCUMENT, _LEAK), (OFFICIAL, _OFFICIAL))

# "Pentagon twierdzi …" with no marker: the institution speaks, the sentence does not say who.
_SPEAKS = re.compile(
    r"twierdz\w*|zapewni\w*|poinformowa\w*|powiedzia\w*|przekaza\w*|oświadczy\w*|stwierdzi\w*|"
    r"ujawni\w*|zapowiedzia\w*|podaje|podają|informuje|informują|ostrzeg\w*|potwierdzi\w*|zaprzeczy\w*",
    re.IGNORECASE,
)

_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCES.split(text or "") if part.strip()]


def name_patterns(names) -> list[re.Pattern]:
    """Whole-word patterns for a source's names, tolerating a Polish case ending of up to 3 letters."""
    patterns = []
    seen = set()
    for name in names:
        value = (name or "").strip()
        if len(value) < 3 or value.casefold() in seen:
            continue
        seen.add(value.casefold())
        patterns.append(re.compile(rf"(?<!\w){re.escape(value)}\w{{0,3}}(?!\w)", re.IGNORECASE))
    return patterns


def _near(sentence: str, rule: re.Pattern, names: list[re.Pattern]) -> bool:
    for marker in rule.finditer(sentence):
        for pattern in names:
            for hit in pattern.finditer(sentence):
                gap = max(hit.start() - marker.end(), marker.start() - hit.end(), 0)
                if gap <= PROXIMITY_CHARS:
                    return True
    return False


def classify_mention(sentences: list[str], index: int, names: list[re.Pattern]) -> str:
    """Label of the mention in ``sentences[index]``: a marker near the name, in that sentence or the next one."""
    for window in (sentences[index], sentences[index + 1] if index + 1 < len(sentences) else ""):
        for label, rule in _RULES:
            if window and _near(window, rule, names):
                return label
    return UNSPECIFIED


def dominant(counts: dict) -> str:
    """The label of the most mentions; empty counts mean the source was checked and nothing marks it."""
    best = [label for label in counts if counts[label] > 0]
    if not best:
        return UNSPECIFIED
    top = max(counts[label] for label in best)
    tied = [label for label in best if counts[label] == top]
    return next((label for label in _PRIORITY if label in tied), tied[0])


def analyze_mentions(text: str, names) -> dict:
    """Rule pass over every sentence that names the source.

    Returns ``{"counts": {label: n}, "undecided": [(sentence index, context)]}`` — ``undecided`` are sentences
    where the source "says" something and no rule marks it, the ones worth an LLM question.
    """
    patterns = name_patterns(names)
    sentences = split_sentences(text)
    counts: dict[str, int] = {}
    undecided: list[tuple[int, str]] = []
    if not patterns:
        return {"counts": counts, "undecided": undecided}
    for index, sentence in enumerate(sentences):
        if not any(pattern.search(sentence) for pattern in patterns):
            continue
        label = classify_mention(sentences, index, patterns)
        if label != UNSPECIFIED:
            counts[label] = counts.get(label, 0) + 1
        elif _SPEAKS.search(sentence):
            context = " ".join(sentences[max(index - 1, 0):index + 2])
            undecided.append((index, context[:900]))
    return {"counts": counts, "undecided": undecided}


def _parse_answers(raw: str) -> list[dict]:
    start = raw.find("[")
    if start < 0:
        return []
    try:
        value, _ = json.JSONDecoder().raw_decode(raw[start:])
    except json.JSONDecodeError:
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def classify_undecided_with_llm(source_name: str, undecided: list[tuple[int, str]], model: str) -> dict[str, int]:
    """One LLM call for the sentences the rules could not decide; returns extra counts by label.

    Only ``anonymous`` / ``official`` / ``leaked_document`` with confidence >= 60 count; ``not_a_source`` and
    ``unspecified`` add nothing, an unusable answer adds nothing (fail open).
    """
    items = undecided[:MAX_LLM_ITEMS]
    if not items:
        return {}
    from library.chunk_llm_analysis import call_model

    listing = "\n".join(f"[{number}] {context}" for number, (_, context) in enumerate(items))
    prompt = f"""Ocena wypowiedzi źródła „{source_name}” w tekście. Dla każdego numerowanego fragmentu rozstrzygnij,
czy informacja pochodzi od:
- anonymous: anonimowego, nieujawnionego urzędnika, przedstawiciela lub źródła (także „nieoficjalnie”),
- official: jawnej, oficjalnej wypowiedzi, komunikatu, oświadczenia lub rzecznika,
- leaked_document: przecieku lub zdobytego dokumentu,
- unspecified: fragment nie pozwala tego ustalić,
- not_a_source: „{source_name}” nie jest tu źródłem informacji.
Opieraj się wyłącznie na treści fragmentu, nie na własnej wiedzy. Przy wątpliwości wybierz unspecified.
Zwróć wyłącznie JSON: [{{"id": 0, "attribution": "anonymous|official|leaked_document|unspecified|not_a_source",
"confidence": 0}}]

Fragmenty:
{listing}"""
    try:
        raw, _ = call_model(prompt, model, max_tokens=1200, operation="source_attribution")
    except Exception:
        logger.exception("source attribution LLM call failed for %s", source_name)
        return {}
    counts: dict[str, int] = {}
    answered: set[int] = set()
    for answer in _parse_answers(raw or ""):
        number = answer.get("id")
        label = answer.get("attribution")
        try:
            confidence = int(answer.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0
        if (not isinstance(number, int) or isinstance(number, bool) or not 0 <= number < len(items)
                or number in answered or label not in (ANONYMOUS, OFFICIAL, LEAKED_DOCUMENT)
                or confidence < MIN_LLM_CONFIDENCE):
            continue
        answered.add(number)
        counts[label] = counts.get(label, 0) + 1
    return counts


def compute_attribution(text: str, names, model: str | None = None) -> dict:
    """``{"attribution", "counts", "method"}`` for one source; ``model`` enables the LLM pass for undecided ones."""
    analysis = analyze_mentions(text, names)
    counts = dict(analysis["counts"])
    method = "rule"
    if model and analysis["undecided"]:
        extra = classify_undecided_with_llm(next(iter(names), ""), analysis["undecided"], model)
        for label, number in extra.items():
            counts[label] = counts.get(label, 0) + number
        if extra:
            method = "llm"
    return {"attribution": dominant(counts), "counts": counts, "method": method}
