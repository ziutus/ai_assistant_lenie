"""Detect country mentions in Polish phrases headed by ``państwo``."""

import re
from collections import Counter
from unicodedata import category

from library.country_adjectives import country_from_adjective


_STATE_ENDINGS = r"(?:o|a|u|em|ie)"
_ADJECTIVE = r"(?P<adjective>[^\W\d_]+(?i:ie|iego|iemu|im))"
_LEFT_EDGE = r"(?<![\w\-‐‑])"
_RIGHT_EDGE = r"(?![\w\-‐‑])"
_ADJECTIVE_FIRST = re.compile(rf"{_LEFT_EDGE}{_ADJECTIVE}\s+(?P<noun>państw{_STATE_ENDINGS}){_RIGHT_EDGE}")
_NOUN_FIRST = re.compile(rf"{_LEFT_EDGE}(?P<noun>[Pp]aństw{_STATE_ENDINGS})\s+{_ADJECTIVE}{_RIGHT_EDGE}")
_UNDERGROUND = re.compile(r"\s+podziemn", re.IGNORECASE)
_NEXT_NONSPACE = re.compile(r"\S")
_ADJECTIVE_ENDINGS = {
    "państwo": "ie",
    "państwa": "iego",
    "państwu": "iemu",
    "państwem": "im",
    "państwie": "im",
}


def detect_country_state_mentions(text: str, raw_entities: list[dict] | None = None) -> dict[str, Counter]:
    """Count agreeing state phrases outside uppercase-start NER spans."""
    spans = [
        (entity["start"], entity["end"])
        for entity in (raw_entities or [])
        if isinstance(entity.get("start"), int) and isinstance(entity.get("end"), int)
        and 0 <= entity["start"] < entity["end"] <= len(text)
        and text[entity["start"]].isupper()
    ]
    found: dict[str, Counter] = {}
    for pattern in (_ADJECTIVE_FIRST, _NOUN_FIRST):
        for match in pattern.finditer(text):
            start, end = match.span()
            adjective = match["adjective"]
            if not adjective.casefold().endswith(_ADJECTIVE_ENDINGS[match["noun"].lower()]):
                continue
            if pattern is _ADJECTIVE_FIRST:
                if _UNDERGROUND.match(text, end):
                    continue
            else:
                following = _NEXT_NONSPACE.search(text, end)
                if not adjective.islower() or (following and not category(following[0]).startswith("P")):
                    continue
            if any(start < raw_end and raw_start < end for raw_start, raw_end in spans):
                continue
            country = country_from_adjective(adjective)
            if country is not None:
                surface = " ".join(match[0].split())
                found.setdefault(country, Counter())[surface] += 1
    return found
