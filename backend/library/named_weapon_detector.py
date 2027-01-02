"""Detect weapon and military system names introduced by a Polish indicator noun.

"francuskich samolotów bojowych Rafale" names the product "Rafale"; the whole phrase is kept as a
surface form so the reader can highlight it. Other occurrences of a confirmed name count too.
Deterministic: no model call. Names used without an indicator belong to the product registry.
"""

import re

from library.city_gazetteer import canonical_city_name
from library.country_gazetteer import canonical_country_name

# Nouns that are followed by a weapon name often enough to accept a previously unseen one.
_STRONG_STEMS = (
    r"samolot(?:u|owi|em|y|ów|om|ami|ach)?", r"samolocie",
    r"myśliw(?:iec|ca|cu|cowi|cem|ce|ców|com|cami|cach)",
    r"bombow(?:iec|ca|cu|cowi|cem|ce|ców|com|cami|cach)",
    r"śmigłow(?:iec|ca|cu|cowi|cem|ce|ców|com|cami|cach)",
    r"czołg(?:u|owi|iem|i|ów|om|ami|ach)?",
    r"dron(?:a|u|owi|em|ie|y|ów|om|ami|ach)?",
    r"pocisk(?:u|owi|iem|i|ów|om|ami|ach)?",
    r"rakiet(?:a|y|ę|ą|om|ami|ach)?", r"rakiecie",
    r"wyrzutni(?:a|ę|ą|om|ami|ach)?",
    r"(?:armato)?haubic(?:a|y|ę|ą|om|ami|ach)?", r"(?:armato)?haubicy",
    r"transporter(?:a|u|owi|em|ze|y|ów|om|ami|ach)?",
)
# "system Windows", "bateria AAA": these need a military qualifier or a known system name.
_WEAK_STEMS = (
    r"system(?:u|owi|em|ie|y|ów|om|ami|ach)?",
    r"bateri(?:a|i|ę|ą|e|om|ami|ach)",
)
_KNOWN_SYSTEMS = frozenset((
    "patriot", "himars", "aegis", "thaad", "s-300", "s-400", "s-500", "samp/t", "nasams", "iris-t",
    "mlrs", "iron dome", "pantsir", "pancyr",
))
_MILITARY = (
    r"bojow", r"wielozadaniow", r"uderzeniow", r"szturmow", r"myśliwsk", r"balistyczn", r"manewrując",
    r"przeciwlotnicz", r"przeciwrakietow", r"przeciwpancern", r"przeciwokrętow", r"rakietow",
    r"artyleryjsk", r"samobieżn", r"hipersoniczn", r"bezzałogow", r"rozpoznawcz",
)
_QUALIFIERS = _MILITARY + (
    r"transportow", r"kierowan", r"francusk", r"amerykańsk", r"rosyjsk", r"ukraińsk", r"irańsk", r"chińsk",
    r"niemieck", r"brytyjsk", r"polsk", r"izraelsk", r"tureck", r"koreańsk", r"południowokoreańsk",
    r"szwedzk", r"włosk", r"europejsk",
)
_SPACE = r"[ \u00a0]+"
_QUALIFIER = (
    r"(?:(?:" + "|".join(_QUALIFIERS) + r")[^\W\d_]*"
    r"|(?:dalekiego|średniego|krótkiego)" + _SPACE + r"zasięgu|typu|klasy)"
)
_PHRASE = re.compile(
    r"(?<![\w-])(?P<before>(?:" + _QUALIFIER + _SPACE + r"){0,3})"
    r"(?:(?P<strong>" + "|".join(_STRONG_STEMS) + r")|(?P<weak>" + "|".join(_WEAK_STEMS) + r"))"
    r"(?P<after>(?:" + _SPACE + _QUALIFIER + r"){0,3})" + _SPACE,
    re.IGNORECASE,
)
_MILITARY_WORD = re.compile(r"(?:" + "|".join(_MILITARY) + r")", re.IGNORECASE)
# One word of a name: "Rafale", "F-35", "K2", "SAMP/T", "Iskander-M", "PAC-3".
_NAME_WORD = re.compile(r"[^\W\d_a-ząćęłńóśźż][^\W_]*(?:[-/][^\W_]+)*(?![\w/-])")
_ADJECTIVE_WORD = re.compile(r"(?:" + "|".join(_QUALIFIERS) + r")", re.IGNORECASE)
_NUMBER_WORD = re.compile(r"\d{1,4}(?![\w.,/-])")
# Abbreviations, carriers, agencies and groups that follow these nouns without naming a weapon.
_NOT_NAMES = frozenset((
    "ai", "usa", "nato", "onz", "ue", "raf", "fpv", "gps", "swift", "icbm", "male", "uav", "c-uas", "us", "air",
    "navy", "army", "cargo", "idf", "irgc", "fbi", "dhl", "lot", "klm", "jal", "tva", "esa", "spacex", "ryanair",
    "zsrr", "huti", "no", "made", "fot", "źródło", "siły", "airbus", "airbusa", "boeing", "boeinga", "stelf",
    "stalf", "vls",
))


def _genitive_only(word: str) -> bool:
    """A possessor or origin ("drony Iranu", "samolot Putina") rather than a name."""
    try:
        from library.transcript_spellcheck import _analyser

        tags = [item[2][2].split(":") for item in _analyser().analyse(word)]
    except Exception:
        return False
    tags = [tag for tag in tags if tag[0] != "ign"]
    cases = [set(part.split(".")) if len(tag) > 2 else set() for tag in tags for part in tag[2:3]]
    return bool(cases) and any("gen" in case for case in cases) and not any("nom" in case for case in cases)


def _is_name_word(word: str) -> bool:
    """False for a word that is a country, city, known non-weapon, adjective or genitive."""
    base = re.sub(r"-(?:u|a|em|ów|ie)$", "", word)  # "IDF-u", "LOT-u"
    if base.casefold() in _NOT_NAMES or word.casefold() in _NOT_NAMES:
        return False
    if canonical_country_name(word) or canonical_city_name(word):
        return False
    if any(char.isdigit() for char in word):
        return True
    if _ADJECTIVE_WORD.match(word):
        return False
    if word.isupper():
        return True
    if word.endswith(("ego", "ej", "ów", "ich", "ych")):
        return False
    return not (word[-1] in "auyi" and _genitive_only(word))  # "Storm" is no Polish genitive


def _name_at(text: str, start: int) -> str | None:
    """Up to three capitalized words ("Storm Shadow", "F-35 Lightning II"), optionally a number ("Falcon 9").

    The name ends before the first word that cannot belong to it ("Shahed Rosja", "Shadow A").
    """
    end = None
    position = start
    for index in range(3):
        match = _NAME_WORD.match(text, position)
        if match is None:
            number = _NUMBER_WORD.match(text, position) if index else None
            if number:
                end = number.end()
            break
        word = match.group()
        if len(word) < 2 or not _is_name_word(word):
            break
        end = match.end()
        if text[end:end + 1] not in (" ", "\u00a0"):
            break
        position = end + 1
    return text[start:end] if end else None


def detect_named_weapons(text: str) -> dict[str, dict]:
    """Return {name: {"count", "variants", "phrases"}} for weapon names introduced by an indicator."""
    strong, weak = {}, {}
    for match in _PHRASE.finditer(text):
        noun = match["strong"] or match["weak"]
        if len(noun) > 1 and noun.isupper():
            continue  # An all-capitals headline: every word looks like a designation.
        name = _name_at(text, match.end())
        if name is None:
            continue
        phrase = text[match.start():match.end() + len(name)]
        military = _MILITARY_WORD.search(match["before"] + match["after"])
        target = strong if match["strong"] or military or name.casefold() in _KNOWN_SYSTEMS else weak
        target.setdefault(name, []).append(phrase)

    weapons = {}
    for name, phrases in strong.items():
        phrases = phrases + weak.get(name, [])
        count = len(re.findall(r"(?<![\w-])" + re.escape(name) + r"(?![\w/-])", text))
        weapons[name] = {"count": count, "variants": list(dict.fromkeys(phrases)), "phrases": len(phrases)}
    return weapons
