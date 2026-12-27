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
_ADJECTIVES = [(re.compile(rf"(?:{stems}){_ENDINGS}"), name) for name, stems in _ADJECTIVE_STEMS.items()]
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
