"""Which country a Polish adjective ("rosyjskich") or genitive phrase ("Federacji Rosyjskiej") names.

A closed list of adjective stems; no LLM. Shared by the institution, state-phrase and hostile-action
detectors — extend it here, not in a caller.
"""

import re

from unidecode import unidecode

from library.country_gazetteer import canonical_country_name

_ADJECTIVE_STEMS = {
    "Afganistan": "afgansk", "Albania": "albansk", "Algieria": "algiersk", "Arabia Saudyjska": "saudyjsk",
    "Argentyna": "argentynsk", "Armenia": "ormiansk", "Australia": "australijsk", "Austria": "austriack",
    "Azerbejdżan": "azerbejdzansk|azersk", "Bahrajn": "bahrajnsk", "Belgia": "belgijsk", "Białoruś": "bialorusk",
    "Brazylia": "brazylijsk", "Bułgaria": "bulgarsk", "Chile": "chilijsk", "Chiny": "chinsk",
    "Chorwacja": "chorwack", "Cypr": "cypryjsk", "Czechy": "czesk", "Dania": "dunsk", "Egipt": "egipsk",
    "Estonia": "estonsk", "Etiopia": "etiopsk", "Filipiny": "filipinsk", "Finlandia": "finsk",
    "Francja": "francusk", "Grecja": "greck", "Gruzja": "gruzinsk", "Hiszpania": "hiszpansk",
    "Holandia": "holendersk|niderlandzk", "Indie": "indyjsk", "Irak": "irack", "Iran": "iransk",
    "Irlandia": "irlandzk", "Islandia": "islandzk", "Izrael": "izraelsk", "Japonia": "japonsk",
    "Jemen": "jemensk", "Jordania": "jordansk", "Kanada": "kanadyjsk", "Katar": "katarsk",
    "Kazachstan": "kazachsk", "Kenia": "kenijsk", "Kolumbia": "kolumbijsk",
    "Korea Południowa": "poludniowokoreansk", "Korea Północna": "polnocnokoreansk", "Kuba": "kubansk",
    "Kuwejt": "kuwejck", "Liban": "libansk", "Libia": "libijsk", "Litwa": "litewsk", "Łotwa": "lotewsk",
    "Maroko": "marokansk", "Meksyk": "meksykansk", "Mołdawia": "moldawsk", "Mongolia": "mongolsk",
    "Niemcy": "niemieck", "Nigeria": "nigeryjsk", "Norwegia": "norwesk", "Oman": "omansk",
    "Pakistan": "pakistansk", "Peru": "peruwiansk", "Polska": "polsk", "Portugalia": "portugalsk",
    "Rosja": "rosyjsk", "Rumunia": "rumunsk", "Serbia": "serbsk", "Słowacja": "slowack",
    "Słowenia": "slowensk", "Somalia": "somalijsk", "Stany Zjednoczone": "amerykansk", "Sudan": "sudansk",
    "Syria": "syryjsk", "Szwajcaria": "szwajcarsk", "Szwecja": "szwedzk", "Tajwan": "tajwansk",
    "Turcja": "tureck", "Ukraina": "ukrainsk", "Uzbekistan": "uzbeck", "Wenezuela": "wenezuelsk",
    "Węgry": "wegiersk", "Wielka Brytania": "brytyjsk", "Wietnam": "wietnamsk", "Włochy": "wlosk",
    "Zjednoczone Emiraty Arabskie": "emirack",
}
_ENDINGS = r"(?:i|ie|a|iego|iej|iemu|im|imi|ich)"  # matched without diacritics, so "a" covers "ą"
# Masculine-personal plural changes the stem itself: "rosyjsk" -> "rosyjscy", "niemieck" -> "niemieccy".
_VIRILE = (("dzk", "dzcy"), ("sk", "scy"), ("ck", "ccy"))


def _forms(stems: str) -> str:
    virile = [stem[:-len(end)] + plural for stem in stems.split("|")
              for end, plural in _VIRILE if stem.endswith(end)]
    return "|".join([rf"(?:{stems}){_ENDINGS}", *virile])


_ADJECTIVES = [(re.compile(_forms(stems)), name) for name, stems in _ADJECTIVE_STEMS.items()]
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
# A language, not a country; and set phrases where the adjective no longer points at one.
_LANGUAGE = "jezyk"
_FIXED_PHRASES = (("frank", "szwajcarsk"), ("ser", "szwajcarsk"), ("klucz", "francusk"))
# Forms the country gazetteer does not resolve.
_GENITIVES = {
    "federacji rosyjskiej": "Rosja", "chrl": "Chiny", "chinskiej republiki ludowej": "Chiny",
    "zea": "Zjednoczone Emiraty Arabskie", "zjednoczonych emiratow": "Zjednoczone Emiraty Arabskie",
    "wegier": "Węgry", "bahrajnu": "Bahrajn", "bahrainu": "Bahrajn",
}
_INDECLINABLE = {"chile", "peru", "kongo", "usa", "rpa", "chrl", "zea", "izrael"}


def country_from_adjective(word: str) -> str | None:
    """Canonical Polish country name of one country adjective, in any case form."""
    folded = unidecode(word).casefold()
    return next((name for pattern, name in _ADJECTIVES if pattern.fullmatch(folded)), None)


def genitive_country(phrase: str) -> str | None:
    """The country a genitive phrase names ("… Rosji"); a nominative ("… Polska …") is not an owner."""
    folded = unidecode(phrase).casefold()
    if folded in _GENITIVES:
        return _GENITIVES[folded]
    if phrase.endswith(("ę", "ą")):  # an object of the sentence, not "ministry of …"
        return None
    name = canonical_country_name(phrase)
    # A nominative is the next phrase, not the owner.
    if name and unidecode(name).casefold() == folded and folded not in _INDECLINABLE:
        return None
    return name


def _part_countries(word: str) -> list[tuple[str, str]]:
    """(surface, country) of an adjective, or of each half of "rosyjsko-ukraiński"; empty unless all resolve."""
    *heads, last = word.split("-")
    found = [(head, country_from_adjective(head[:-1] + "i") or country_from_adjective(head[:-1] + "a"))
             for head in heads if head.casefold().endswith("o")]
    found.append((last, country_from_adjective(last)))
    if len(found) != len(heads) + 1 or not all(country for _, country in found):
        return []  # "południowo-amerykański" is not the United States
    return found


def _is_name_part(text: str, words: list, index: int) -> bool:
    """A capitalised adjective next to a capitalised word belongs to a proper name ("Arabia Saudyjska")."""
    word = words[index]
    if not word[0][0].isupper():
        return False
    if unidecode(word[0]).casefold().startswith("pols"):
        return True  # capitalised "Polska" is nearly always the country itself
    for left, right in ((index - 1, index), (index, index + 1)):
        other = left if right == index else right
        if 0 <= other < len(words) and words[other][0][0].isupper() \
                and not text[words[left].end():words[right].start()].strip():
            return True
    return False


def _is_not_a_country(words: list, index: int) -> bool:
    folded = unidecode(words[index][0]).casefold()
    around = [unidecode(words[i][0]).casefold() for i in (index - 1, index + 1) if 0 <= i < len(words)]
    if any(neighbour.startswith(_LANGUAGE) for neighbour in around):
        return True
    return any(folded.startswith(adjective) and any(n.startswith(noun) and len(n) <= len(noun) + 3 for n in around)
               for noun, adjective in _FIXED_PHRASES)


def detect_country_adjectives(text: str) -> list[dict]:
    """Countries named by an adjective in ``text``: ``[{name, variants, count}]``, most mentioned first."""
    words = list(_WORD.finditer(text or ""))
    variants: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for index, match in enumerate(words):
        found = _part_countries(match[0])
        if not found or _is_name_part(text, words, index) or _is_not_a_country(words, index):
            continue
        for surface, country in found:
            counts[country] = counts.get(country, 0) + 1
            if surface not in variants.setdefault(country, []):
                variants[country].append(surface)
    return [{"name": name, "variants": variants[name], "count": counts[name]}
            for name in sorted(counts, key=lambda n: (-counts[n], n))]
