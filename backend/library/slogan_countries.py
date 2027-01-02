"""Countries inside slogans written in capitals, which spaCy does not report (doc #11365).

"NIE POZWÓL, BY TAJWAN STAŁ SIĘ UKRAINĄ" — only runs of at least three all-capital words are read.
"AMERYKĘ" in such a slogan means the United States ("DBAJCIE NAJPIERW O AMERYKĘ"), unless a
neighbouring word names another America ("AMERYKĘ ŁACIŃSKĄ"). The closed rule applies nowhere else.
"""

import re
from collections import Counter

from unidecode import unidecode

from library.country_gazetteer import canonical_country_name

_WORD = r"[^\W\d_a-ząćęłńóśźż]+(?![^\W\d_])"
_RUN = re.compile(rf"(?<![^\W\d_]){_WORD}(?:[ \t\u00a0,\-–]+{_WORD}){{2,}}")
_AMERICA = frozenset({"ameryka", "ameryki", "ameryce", "ameryke"})
_OTHER_AMERICA = re.compile(r"(?:polnocn|poludniow|lacinsk|srodkow)\w*")
_UNITED_STATES = "Stany Zjednoczone"
_MAX_NAME_WORDS = 3


def _slogan_mentions(run: str):
    """(country, surface) of every country name inside one capital-letter run, longest first."""
    words = list(re.finditer(r"[^\W\d_]+", run))
    folded = [unidecode(word[0]).casefold() for word in words]
    index = 0
    while index < len(words):
        for size in range(min(_MAX_NAME_WORDS, len(words) - index), 0, -1):
            surface = run[words[index].start():words[index + size - 1].end()]
            country = canonical_country_name(surface)
            if country is None and size == 1 and folded[index] in _AMERICA:
                neighbours = folded[max(0, index - 1):index] + folded[index + 1:index + 2]
                if not any(_OTHER_AMERICA.fullmatch(word) for word in neighbours):
                    country = _UNITED_STATES
            if country is not None:
                yield country, surface
                index += size - 1
                break
        index += 1


def detect_slogan_countries(text: str, raw_entities: list[dict] | None = None) -> dict[str, Counter]:
    """Country mentions of the slogans, minus the ones spaCy already reported with the same spelling."""
    found: dict[str, Counter] = {}
    for run in _RUN.finditer(text):
        for country, surface in _slogan_mentions(run[0]):
            found.setdefault(country, Counter())[surface] += 1
    for entity in raw_entities or []:
        surface = " ".join((entity.get("text") or "").split())
        for country, surfaces in found.items():
            if surfaces[surface] > 0:
                surfaces[surface] -= 1
    return {country: +surfaces for country, surfaces in found.items() if +surfaces}
