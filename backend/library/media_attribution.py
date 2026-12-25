"""Media outlets named in an attribution phrase that the NER model missed.

spaCy drops a quoted title in a long text ('Według "Brussels Times"'), so nothing marks it and it never becomes a
cited source. Only outlets already in the organization registry (``organization_type='media'``) are matched, and
only directly after "według" / "jak pisze" and similar, so a person or an institution is never picked up.
"""

import logging
import re
from collections import Counter

from sqlalchemy import select

from library.db.models import Organization, OrganizationAlias

logger = logging.getLogger(__name__)

_WORD = r"[a-ząćęłńóśźż-]+"
_MEDIA_NOUN = (
    r"(?:dziennik(?:a|u|iem)?|gazet(?:a|y|ę|ą|ie)|tygodnik(?:a|u|iem)?|miesięcznik(?:a|u|iem)?"
    r"|magazyn(?:u|ie|em)?|portal(?:u|em)?|serwis(?:u|ie|em)?|agencj(?:a|i|ę|ą)|telewizj(?:a|i|ę|ą)"
    r"|stacj(?:a|i|ę|ą))"
)
_CUE = (
    r"(?:według|wg\.?|zdaniem|jak\s+(?:pisze|podaje|informuje|donosi|ujawnia|napisał[ao]?|podał[ao]?)"
    r"|jak\s+wynika\s+z\s+(?:ustaleń|informacji|publikacji|artykułu))"
)
# The cue, optionally with a media noun and its descriptions ("według brytyjskiego dziennika"), then the name.
_PREFIX = rf"\b(?i:{_CUE})\s+(?:(?:{_WORD}\s+){{0,2}}{_MEDIA_NOUN}\s+(?:{_WORD}\s+)?)?"
# "Republika" alone is a state far more often than the television; common_word_media.py decides those.
_COMMON_WORDS = {"republika", "republiki", "republice", "republikę", "republiką"}
_CONSONANT_END = re.compile(r"[bdfgklmnprstwz]$", re.IGNORECASE)


def _name_pattern(names: list[str]) -> str:
    parts = []
    for name in sorted(names, key=len, reverse=True):
        ending = r"(?:['’]?(?:a|owi|em|ie))?" if _CONSONANT_END.search(name) else ""
        parts.append(re.escape(name) + ending)
    return "|".join(parts)


def find_attributed_outlets(text: str, outlets: dict[str, list[str]]) -> dict[str, Counter]:
    """Return ``{canonical name: Counter(surface form)}`` for outlets standing in an attribution phrase.

    ``outlets`` maps the canonical name to every registered spelling. Names are matched case-sensitively; an
    opening quotation mark requires the closing one right after the name, so a part of a longer title is no hit.
    """
    owners: dict[str, str] = {}
    for canonical, spellings in outlets.items():
        for spelling in (canonical, *spellings):
            name = spelling.strip().removeprefix("The ")
            if len(name) >= 3 and name.casefold() not in _COMMON_WORDS:
                owners.setdefault(name, canonical)
    if not owners:
        return {}
    pattern = re.compile(
        rf"{_PREFIX}(?P<open>[\"„“«])?(?P<name>(?:The\s+)?(?:{_name_pattern(list(owners))}))(?!\w)"
        r"(?(open)(?=[\"”“»]))"
    )
    names_by_length = sorted(owners, key=len, reverse=True)
    found: dict[str, Counter] = {}
    for match in pattern.finditer(text):
        surface = match["name"]
        base = re.sub(r"^The\s+", "", surface)
        canonical = next((owners[name] for name in names_by_length
                          if re.fullmatch(_name_pattern([name]), base)), None)
        if canonical:
            found.setdefault(canonical, Counter())[surface] += 1
    return found


def has_attribution(text: str) -> bool:
    """Cheap check that spares the registry read for a text with no attribution phrase."""
    return re.search(rf"(?i)\b{_CUE}(?!\w)", text) is not None


def registry_media_outlets(session) -> dict[str, list[str]]:
    """Canonical name and aliases of every media organization; empty when the registry cannot be read."""
    try:
        outlets: dict[str, list[str]] = {
            name: [] for name in session.scalars(select(Organization.canonical_name).where(
                Organization.organization_type == "media",
            )).all()
        }
        rows = session.execute(
            select(Organization.canonical_name, OrganizationAlias.alias)
            .join(OrganizationAlias, OrganizationAlias.organization_id == Organization.id)
            .where(Organization.organization_type == "media")
        ).all()
        for canonical, alias in rows:
            outlets.setdefault(canonical, []).append(alias)
        return outlets
    except Exception:
        logger.warning("Media outlet registry unavailable", exc_info=True)
        return {}
