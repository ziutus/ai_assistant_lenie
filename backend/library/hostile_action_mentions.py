"""Hostile state actions named in a text: who attacks ("rosyjskich ataków informacyjnych") and, when the
text says so, whom.

Deterministic, no LLM. A closed lexicon of actions; the actor comes from a country adjective before the
phrase or a genitive country after it, the target only from an explicit construction ("… na Ukrainę",
"Szwecja jest celem …"). Nothing is guessed: no construction, no target. A negated or hypothetical
sentence is reported as such, and "nie jest priorytetowym celem" is a target of lower priority, not a
denial. Callers only propose from this (ADR-033).
"""

import re
from dataclasses import dataclass, field

from library.country_adjectives import country_from_adjective, genitive_country
from library.country_gazetteer import canonical_country_name

_HEAD = r"atak(?:i|u|iem|owi|ów|om|ami|ach)?"
_CAMPAIGN = r"kampani(?:a|i|ę|ą|e|om|ami|ach)"
_OPERATION = r"operacj(?:a|i|ę|ą|e|om|ami|ach)"
# action key -> (label used in event titles, pattern)
ACTIONS: dict[str, tuple[str, str]] = {
    "information_attack": ("Ataki informacyjne", rf"{_HEAD}\s+informacyjn\w+|informacyjn\w+\s+{_HEAD}"),
    "cyberattack": ("Cyberataki", rf"cyber{_HEAD}"),
    "hybrid_attack": ("Ataki hybrydowe", rf"{_HEAD}\s+hybrydow\w+|hybrydow\w+\s+{_HEAD}"),
    "disinformation": ("Kampanie dezinformacyjne", rf"{_CAMPAIGN}\s+dezinformacyjn\w+"),
    "influence_operation": (
        "Operacje wpływu",
        rf"(?:{_OPERATION}|{_CAMPAIGN})\s+wpływu|{_OPERATION}\s+informacyjn\w+",
    ),
}
_PATTERNS = [(key, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)", re.IGNORECASE))
             for key, (_label, pattern) in ACTIONS.items()]

_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”*_)]*\s+(?=[\"„*_(]*[A-ZĄĆĘŁŃÓŚŹŻ])|\n+")
_CLAUSE_BREAK = re.compile(r"[,;:()–—]|\s-\s")
# A qualifier that may stand between the country adjective and the phrase ("rosyjskich zmasowanych …").
_QUALIFIER = re.compile(r"\w+(?:ych|ich|ymi|imi|ym|im|ej)", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:nie(?!\s+tylko\b)|brak\w*|bez|żadn\w+|nigdy)\b", re.IGNORECASE)
_HYPOTHETICAL = re.compile(r"\b(?:może|mogą|mógł\w*|mogł\w*|gdyby|jeśli|jeżeli|obaw\w*|ryzyk\w*|groźb\w*)\b",
                           re.IGNORECASE)
_TYPE_SUFFIX = re.compile(r"\s+typu\s+[\w-]+")
_TARGET_PREPOSITION = re.compile(
    r"\s+(?P<preposition>(?:wymierzon|skierowan)\w+\s+(?:w|na|przeciw(?:ko)?)|na|przeciw(?:ko)?|wobec)\s+",
    re.IGNORECASE,
)
_COPULA = r"(?:jest|są|był[aoy]?|pozostaje|pozostają|stał[aoy]?\s+się|staje\s+się|będzie)"
# "<subject> [nie] jest [priorytetowym] celem [dla] <phrase>"
_SUBJECT_IS_TARGET = re.compile(
    rf"(?P<negation>\bnie\s+)?\b{_COPULA}\s+(?P<modifiers>(?:\w+\s+){{0,2}})cel(?:em)?\s+(?:dla\s+)?$",
    re.IGNORECASE,
)
# "[głównym] celem <phrase> jest <country>"
_CEL_BEFORE = re.compile(r"(?P<modifiers>(?:\w+\s+){0,2})\bcelem\s+$", re.IGNORECASE)
_TARGET_FOLLOWS = re.compile(rf"\s+(?P<negation>nie\s+)?{_COPULA}\s+", re.IGNORECASE)
_PRIORITY = re.compile(r"priorytet|główn|najważniejsz|pierwszoplanow|kluczow|podstawow", re.IGNORECASE)
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")

STATED, LOW_PRIORITY, NEGATED, HYPOTHETICAL = "stated", "low_priority", "negated", "hypothetical"


@dataclass
class HostileAction:
    action: str
    label: str
    phrase: str
    sentence: str
    actors: list[str] = field(default_factory=list)  # canonical Polish country names
    targets: list[str] = field(default_factory=list)
    status: str = STATED
    years: list[int] = field(default_factory=list)


def _sentences(text: str):
    start = 0
    for match in _SENTENCE_END.finditer(text):
        yield text[start:match.start()].strip()
        start = match.end()
    yield text[start:].strip()


def _actors_before(sentence: str, start: int) -> tuple[list[str], int]:
    """Countries named by the adjectives before the phrase, and where that run of words starts."""
    words = list(_WORD.finditer(sentence[:start]))
    found, begin, end, skipped = [], start, start, False
    while words:
        word = words.pop()
        gap = sentence[word.end():end].strip()
        if gap and not (gap == "," and found):
            break
        country = country_from_adjective(word[0])
        if country:
            found.insert(0, country)
            begin = end = word.start()
        elif found and word[0].casefold() in ("i", "oraz"):
            end = word.start()
        elif not found and not skipped and _QUALIFIER.fullmatch(word[0]):
            skipped, end = True, word.start()
        else:
            break
    return list(dict.fromkeys(found)), begin


def _country_at(sentence: str, position: int, resolve) -> tuple[str | None, int]:
    """The longest capitalised 1–4 word country starting at ``position``."""
    ends, at = [], position
    while len(ends) < 4 and (match := _WORD.match(sentence, at)):
        ends.append(match.end())
        if sentence[match.end():match.end() + 1] != " ":
            break
        at = match.end() + 1
    if not ends or not sentence[position].isupper():
        return None, position
    for stop in reversed(ends):
        if country := resolve(sentence[position:stop]):
            return country, stop
    return None, position


def _countries_at(sentence: str, position: int, resolve) -> tuple[list[str], int]:
    """"Polskę i Litwę": a list of countries joined by commas, "i" or "oraz"."""
    found, end = [], position
    while True:
        country, stop = _country_at(sentence, position, resolve)
        if not country:
            return found, end
        found.append(country)
        end = stop
        joint = re.compile(r"(?:,\s*|\s+(?:i|oraz)\s+)").match(sentence, stop)
        if not joint:
            return found, end
        position = joint.end()


def _country_ending_at(text: str) -> str | None:
    for word in list(_WORD.finditer(text))[-4:]:
        phrase = text[word.start():]
        if phrase[0].isupper() and (country := canonical_country_name(phrase)):
            return country
    return None


def _analyse(sentence: str, match: re.Match, action: str) -> HostileAction:
    actors, begin = _actors_before(sentence, match.start())
    after = match.end()
    if suffix := _TYPE_SUFFIX.match(sentence, after):
        after = suffix.end()
    if sentence[after:after + 1] == " ":
        owners, stop = _countries_at(sentence, after + 1, genitive_country)
        if owners:
            actors, after = list(dict.fromkeys([*actors, *owners])), stop

    found = HostileAction(action, ACTIONS[action][0], match[0], sentence, actors=actors,
                          years=sorted({int(year) for year in _YEAR.findall(sentence)}))
    before = sentence[:begin]
    copula_negation = None  # (negation, modifiers) of a "… celem …" construction
    if celem := _SUBJECT_IS_TARGET.search(before):
        if subject := _country_ending_at(before[:celem.start()].rstrip()):
            found.targets = [subject]
            copula_negation = (celem["negation"], celem["modifiers"])
    if not found.targets and (cel := _CEL_BEFORE.search(before)) and (copula := _TARGET_FOLLOWS.match(sentence, after)):
        found.targets, _ = _countries_at(sentence, copula.end(), canonical_country_name)
        if found.targets:
            copula_negation = (copula["negation"], cel["modifiers"])
    if not found.targets and (preposition := _TARGET_PREPOSITION.match(sentence, after)):
        targets, stop = _countries_at(sentence, preposition.end(), canonical_country_name)
        # "na Litwie", "na Węgrzech" say where, not whom.
        if targets and not (preposition["preposition"].casefold() == "na"
                            and sentence[:stop].endswith(("ie", "ech"))):
            found.targets = targets
    found.targets = [target for target in found.targets if target not in found.actors]

    if sentence.rstrip("\"”*_) ").endswith("?") or _HYPOTHETICAL.search(sentence):
        found.status = HYPOTHETICAL
    elif copula_negation is not None:
        negation, modifiers = copula_negation
        if negation:
            found.status = LOW_PRIORITY if _PRIORITY.search(modifiers) else NEGATED
    elif _NEGATION.search(_CLAUSE_BREAK.split(before)[-1]):
        found.status = NEGATED
    return found


def detect_hostile_actions(text: str) -> list[HostileAction]:
    """Every mention of a lexicon action that names its actor country, in text order."""
    result = []
    for sentence in _sentences(text or ""):
        matches = sorted(((match, key) for key, pattern in _PATTERNS for match in pattern.finditer(sentence)),
                         key=lambda item: (item[0].start(), -item[0].end()))
        taken = -1
        for match, action in matches:
            if match.start() < taken:
                continue
            taken = match.end()
            found = _analyse(sentence, match, action)
            if found.actors:
                result.append(found)
    return result
