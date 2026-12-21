"""Closed supplements for complete organization names missed by spaCy."""

import re


_ICE_MENTION = re.compile(
    r"(?<!\w)Urz(?:ąd|ędu|ędowi|ędem|ędzie)[ \u00a0]+do[ \u00a0]+spraw"
    r"[ \u00a0]+Imigracji[ \u00a0]+i[ \u00a0]+Ceł(?!\w)"
)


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
