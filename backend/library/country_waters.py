"""Detect lowercase water phrases as country mentions without NER or model calls."""

import re
from collections import Counter

from library.country_gazetteer import canonical_country_name
from library.place_mention_gazetteer import _fold


_WATERS = re.compile(r"\b(wody|wod|wodach|wodami|wodom)\s+(\w+)\b")


def detect_country_waters(text: str, raw_entities: list[dict] | None = None) -> dict[str, Counter]:
    """Count water/country words unless an uppercase-start raw entity overlaps them."""
    # Lowercase raw mentions (including lone ADJ country words) are dropped by aggregation.
    spans = [
        (entity["start"], entity["end"])
        for entity in (raw_entities or [])
        if isinstance(entity.get("start"), int) and isinstance(entity.get("end"), int)
        and 0 <= entity["start"] < entity["end"] <= len(text)
        and text[entity["start"]].isupper()
    ]
    found: dict[str, Counter] = {}
    for match in _WATERS.finditer(_fold(text)):
        start, end = match.span()
        if not text[start].islower() or not text[match.start(2)].islower():
            continue
        if any(start < raw_end and raw_start < end for raw_start, raw_end in spans):
            continue
        country = canonical_country_name(text[match.start(2):match.end(2)])
        if country is not None:
            surface = " ".join(text[start:end].split())
            found.setdefault(country, Counter())[surface] += 1
    return found
