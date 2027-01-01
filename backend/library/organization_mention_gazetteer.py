"""Closed supplements for complete organization names missed by spaCy."""

import re
from collections import Counter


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


WESTERN_STATES = "Państwa Zachodu"
# A closed list of agreeing forms: "kraje zachodniej Afryki" and "zachodnioafrykańskie" do not match.
_WESTERN_STATES_FORMS = (
    (("kraje", "państwa"), "zachodnie"),
    (("krajów", "państw"), "zachodnich"),
    (("krajom", "państwom"), "zachodnim"),
    (("krajami", "państwami"), "zachodnimi"),
    (("krajach", "państwach"), "zachodnich"),
)
_WESTERN_STATES_MENTION = re.compile(
    r"(?<![\w-])(?:" + "|".join(
        rf"(?:{'|'.join(nouns)})\s+{adjective}" for nouns, adjective in _WESTERN_STATES_FORMS
    ) + r")(?![\w-])",
    re.IGNORECASE,
)


def detect_western_states(text: str) -> Counter:
    """Surface forms of "kraje zachodnie" / "państwa zachodnie", which spaCy does not report."""
    return Counter(" ".join(match[0].split()) for match in _WESTERN_STATES_MENTION.finditer(text))
