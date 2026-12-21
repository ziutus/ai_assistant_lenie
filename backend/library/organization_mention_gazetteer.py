"""Closed supplements for complete organization names missed by spaCy."""

import re
from bisect import bisect_left
from collections import Counter


_ROYAL_COURT_NAME = "Dwór królewski Norwegii"
_POLISH_DIACRITICS = str.maketrans("ĄĆĘŁŃÓŚŹŻąćęłńóśźż", "ACELNOSZZacelnoszz")
_ROYAL_COURT_MENTION = re.compile(
    r"\b[dD](?:wor\s+krolewski|woru\s+krolewskiego|worowi\s+krolewskiemu"
    r"|worem\s+krolewskim|worze\s+krolewskim)\b"
)
_NORWAY_CONTEXT = re.compile(r"\b(?:norwegi\w*|norwesk\w*|oslo|harald\s+v|mette-marit|haakon|sonja)\b", re.IGNORECASE)
_CONTEXT_DISTANCE = 1500


_ICE_MENTION = re.compile(
    r"(?<!\w)Urz(?:ąd|ędu|ędowi|ędem|ędzie)[ \u00a0]+do[ \u00a0]+spraw"
    r"[ \u00a0]+Imigracji[ \u00a0]+i[ \u00a0]+Ceł(?!\w)"
)


def detect_org_mentions(text: str, raw_entities: list[dict] | None = None) -> dict[str, Counter]:
    """Count missed royal court mentions supported by nearby Norwegian context."""
    # One-to-one folding keeps match offsets aligned with the source text.
    folded = text.translate(_POLISH_DIACRITICS)
    mentions = list(_ROYAL_COURT_MENTION.finditer(folded))
    if not mentions:
        return {}
    context = list(_NORWAY_CONTEXT.finditer(folded))
    if not context:
        return {}

    already = Counter((entity.get("text") or "").casefold() for entity in (raw_entities or []))
    surfaces: Counter[str] = Counter()
    for mention in mentions:
        # Find the first cue that could overlap the window, measuring from the nearest edges.
        index = bisect_left(context, mention.start() - _CONTEXT_DISTANCE, key=lambda match: match.end())
        if index == len(context) or context[index].start() > mention.end() + _CONTEXT_DISTANCE:
            continue
        surface = " ".join(text[mention.start():mention.end()].split())
        key = surface.casefold()
        if already[key]:
            already[key] -= 1
        else:
            surfaces[surface] += 1

    return {_ROYAL_COURT_NAME: surfaces} if surfaces else {}


def restore_ice_mentions(entities: list[dict], window: str) -> list[dict]:
    """Restore the full ICE name and consume only spans inside that mention."""
    matches = list(_ICE_MENTION.finditer(window))
    if not matches:
        return entities
    result = [
        entity for entity in entities
        if not (
            isinstance(entity.get("start"), int)
            and isinstance(entity.get("end"), int)
            and any(match.start() <= entity["start"] < entity["end"] <= match.end() for match in matches)
        )
    ]
    result.extend({
        "text": match.group(), "label": "orgName", "lemma": "ICE",
        "start": match.start(), "end": match.end(), "pos": "PROPN",
    } for match in matches)
    return result
