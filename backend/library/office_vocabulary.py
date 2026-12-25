"""Conservative, adjacent Polish office/country mentions; no network or LLM.

Two kinds: offices with a Wikidata holder lookup (premier, prezydent, kanclerz, Pentagon) and functions
(parliament speakers, ministers, spokespersons, service chiefs) that are only marked, the country optional.
"""
import re

from unidecode import unidecode

from library.country_gazetteer import canonical_country_name, detect_countries

VOCABULARY = {
    "premier": ("Premier", True, "P6"),
    "prezydent": ("Prezydent", True, "P35"),
    "kanclerz": ("Kanclerz", True, "P6"),
    "us_secretary_of_defense": ("Sekretarz obrony USA", False, "P1308"),
    "speaker": ("Przewodniczący parlamentu", False, None),
    "deputy_speaker": ("Wiceprzewodniczący parlamentu", False, None),
    "minister": ("Minister", False, None),
    "deputy_minister": ("Wiceminister", False, None),
    "spokesperson": ("Rzecznik", False, None),
    "service_chief": ("Szef służby", False, None),
}
# Functions belong to many countries: the one found in the phrase is kept, without one the field stays empty.
OPTIONAL_COUNTRY = frozenset(code for code, data in VOCABULARY.items() if data[2] is None)
_OFFICE = re.compile(r"\b(premier(?:a|owi|em|ze)?|prezyden(?:t(?:a|owi|em)?|cie)|kanclerz(?:a|owi|em|u)?)\b", re.I)
_DEFENSE = re.compile(
    r"\b(?:szef(?:a|em|owi|ie)?\s+Pentagonu|"
    r"(?:sekretarz(?:a|em|owi|u)?|minist(?:er|r(?:a|owi|em|ze)))\s+obrony\s+"
    r"(?:USA|Stanów\s+Zjednoczonych)|sekretarz(?:a|em|owi|u)?\s+wojny\s+USA)\b", re.I)
# Adjective stems (folded). The shared gazetteer limits how long an ending may be and misses several of them;
# extending it would also change country tagging, so offices keep their own table.
_ADJECTIVE_STEMS = {
    "Afganistan": "afgansk", "Arabia Saudyjska": "saudyjsk", "Argentyna": "argentynsk", "Armenia": "ormiansk",
    "Australia": "australijsk", "Austria": "austriack", "Belgia": "belgijsk", "Białoruś": "bialorusk",
    "Brazylia": "brazylijsk", "Bułgaria": "bulgarsk", "Chiny": "chinsk", "Chorwacja": "chorwack", "Czechy": "czesk",
    "Dania": "dunsk", "Egipt": "egipsk", "Estonia": "estonsk", "Finlandia": "finsk", "Francja": "francusk",
    "Grecja": "greck", "Gruzja": "gruzinsk", "Hiszpania": "hiszpansk", "Holandia": "holendersk|niderlandzk",
    "Indie": "indyjsk", "Irak": "irack", "Iran": "iransk", "Irlandia": "irlandzk", "Islandia": "islandzk",
    "Izrael": "izraelsk", "Japonia": "japonsk", "Jemen": "jemensk", "Kanada": "kanadyjsk", "Kenia": "kenijsk",
    "Kolumbia": "kolumbijsk", "Korea Południowa": "poludniowokoreansk", "Korea Północna": "polnocnokoreansk",
    "Kuba": "kubansk", "Liban": "libansk", "Libia": "libijsk", "Litwa": "litewsk", "Łotwa": "lotewsk",
    "Meksyk": "meksykansk", "Mołdawia": "moldawsk", "Mongolia": "mongolsk", "Niemcy": "niemieck",
    "Norwegia": "norwesk", "Pakistan": "pakistansk", "Polska": "polsk", "Portugalia": "portugalsk",
    "Rosja": "rosyjsk", "Rumunia": "rumunsk", "Serbia": "serbsk", "Słowacja": "slowack", "Słowenia": "slowensk",
    "Stany Zjednoczone": "amerykansk", "Syria": "syryjsk", "Szwajcaria": "szwajcarsk", "Szwecja": "szwedzk",
    "Turcja": "tureck", "Ukraina": "ukrainsk", "Wenezuela": "wenezuelsk", "Węgry": "wegiersk",
    "Wielka Brytania": "brytyjsk", "Włochy": "wlosk",
}
_ADJECTIVES = [(re.compile(rf"(?:{stems})(?:i|a|iego|iej|iemu|im|a)"), name) for name, stems in _ADJECTIVE_STEMS.items()]
# Genitives the gazetteer stems do not reach.
_GENITIVES = {"wegier": "Węgry", "republiki poludniowej afryki": "Republika Południowej Afryki"}


def _country_after(words):
    return _GENITIVES.get(unidecode(words).casefold()) or canonical_country_name(words)


def _country_from_adjective(word):
    folded = unidecode(word).casefold()
    return next((name for pattern, name in _ADJECTIVES if pattern.fullmatch(folded)), None)


_UPPER_WORD = r"(?-i:[A-ZĄĆĘŁŃÓŚŹŻ])[\w-]*"
_ADJECTIVE = r"(?:[\w-]+(?:sk|ck|dzk)(?:i|a|iego|iej|iemu|im|ą)\s+)"
_CHAIR = (r"(?:przewodnicząc(?:y|a|ego|ej|emu|ym|ą)|marszał(?:ek|ka|kowi|kiem|kini)|"
          r"spiker(?:a|owi|em|ka|ki|ce|kę|ką)?)")
_PARLIAMENT = (r"(?:Izby\s+(?:Gmin|Lordów|Reprezentantów)|Sejmu|Senatu|Bundestagu|Knesetu|Dumy(?:\s+Państwowej)?|"
               rf"(?:{_ADJECTIVE})?parlamentu(?:\s+Europejskiego)?)")
_PARLIAMENT_COUNTRY = {"gmin": "Wielka Brytania", "lordów": "Wielka Brytania", "bundestagu": "Niemcy",
                       "knesetu": "Izrael", "dumy": "Rosja"}
_MINISTER = r"minist(?:er|erka|erki|erce|erkę|erką|ra|rowi|rem|rze|rowie|rów)"
_PORTFOLIO = (r"(?:ds\.\s+(?:(?-i:[A-ZĄĆĘŁŃÓŚŹŻ])[\w-]*|[\w-]+(?:\s+[\w-]+(?:ego|ej|ych))*)|"
              r"spraw\s+(?:zagranicznych|wewnętrznych)|obrony(?:\s+narodowej)?|finansów|sprawiedliwości|zdrowia|"
              r"gospodarki|energii|kultury|edukacji|rolnictwa|transportu|handlu)")
_SHADOW = rf"(?:\s+w\s+{_ADJECTIVE}?gabinecie\s+cieni)"
_SPOKES = r"(?:rzecznik(?:a|owi|iem)?|rzecznicz(?:ka|ki|ce|kę|ką))"
_SPOKES_OF = (rf"(?:(?:ministerstwa|resortu)(?:\s+{_PORTFOLIO})?|policji|rządu|prezydenta|premiera|prokuratury|"
              rf"armii|partii|Praw\s+{_UPPER_WORD}|{_UPPER_WORD})")
_CHIEF = r"(?:szef(?:a|owi|em|ie|owa|owej|ową)?|dyrektor(?:a|owi|em|ze|ka|ki|ce|kę|ką)?)"
_SERVICES = {
    "CIA": "Stany Zjednoczone", "FBI": "Stany Zjednoczone", "NSA": "Stany Zjednoczone",
    "MI5": "Wielka Brytania", "MI6": "Wielka Brytania", "FSB": "Rosja", "SWR": "Rosja", "GRU": "Rosja",
    "Mosadu": "Izrael", "BND": "Niemcy", "ABW": "Polska", "CBA": "Polska", "SKW": "Polska", "SWW": "Polska",
}
_SERVICE = rf"(?:(?-i:{'|'.join(_SERVICES)})|wywiadu|kontrwywiadu|służb\s+specjalnych)(?![\w-])"
_FUNCTIONS = tuple((code, re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)) for code, pattern in (
    ("deputy_speaker", rf"wice{_CHAIR}\s+{_PARLIAMENT}"),
    ("speaker", rf"{_CHAIR}\s+{_PARLIAMENT}"),
    ("deputy_minister", rf"(?:wice{_MINISTER}\s+|zastępc(?:a|y|ę|ą|zyni)\s+{_MINISTER}a?\s+){_PORTFOLIO}"
                        rf"{_SHADOW}?"),
    ("minister", rf"{_MINISTER}\s+{_PORTFOLIO}{_SHADOW}?"),
    ("spokesperson", rf"{_SPOKES}\s+{_SPOKES_OF}"),
    ("service_chief", rf"{_CHIEF}\s+{_SERVICE}"),
))


def _function_country(text, match):
    """(country name or None, start, end) from the phrase, the words after it or the adjective before it."""
    start, end = match.span()
    for word in re.findall(r"[\w-]+", match[0]):
        name = _country_from_adjective(word) or _SERVICES.get(word) or _PARLIAMENT_COUNTRY.get(word.lower())
        if name:
            return name, start, end
    after = re.match(r"\s+([\w-]+(?:\s+[\w-]+){0,3})", text[end:])
    if after:
        words = list(re.finditer(r"[\w-]+", after[0]))
        for n in range(len(words), 0, -1):
            phrase = after[0][words[0].start():words[n - 1].end()]
            name = _country_after(phrase) if phrase[0].isupper() else None
            if name:
                return name, start, end + words[n - 1].end()
    before = re.search(r"\b(\w+)\s+$", text[:start])
    name = _country_from_adjective(before[1]) if before else None
    return (name, before.start(), end) if name else (None, start, end)


_EXCLUDED = re.compile(
    r"(?:\b(?:był\w*|przyszł\w*|niedoszł\w*|zastępc\w*)\s+|\bex[- ]|\bkandydat\w*\s+na\s+)$", re.I)


def sentence_at(text, start, end):
    # Do not split the abbreviation in '1945 r.' from the rest of its sentence.
    # ".**" closes a sentence too, and every list item starts a new one.
    boundaries = list(re.finditer(r"""(?<!\br)[.!?][*"”]*(?:\s+|$)|\n\s*\n|\n(?=\s*(?:[*+•-]|\d+\.)\s)""", text))
    left = max((m.end() for m in boundaries if m.end() <= start), default=0)
    right = min((m.end() for m in boundaries if m.start() >= end), default=len(text))
    return text[left:right].strip()


def detect_mentions(text):
    found = []

    def add(start, end, code, country=None):
        if _EXCLUDED.search(text[:start]) or re.match(r"\s*[-–]?\s*elekt\b", text[end:], re.I):
            return
        found.append(dict(phrase=text[start:end], start=start, end=end,
                          anchor_quote=sentence_at(text, start, end), office_code=code, country_slug=country))

    for match in _DEFENSE.finditer(text):
        add(*match.span(), "us_secretary_of_defense")
    for match in _OFFICE.finditer(text):
        word = match[0].lower()
        code = "prezydent" if word.startswith("prezyden") else "premier" if word.startswith("premier") else "kanclerz"
        if _EXCLUDED.search(text[:match.start()]) or re.match(r"\s+elekt\b", text[match.end():], re.I):
            continue
        # Try complete country names, longest first. The entire window must be a country.
        after = re.match(r"\s+([\w-]+(?:\s+[\w-]+){0,3})", text[match.end():])
        options = []
        if after:
            words = list(re.finditer(r"[\w-]+", after[0]))
            for n in range(len(words), 0, -1):
                country_text = after[0][words[0].start():words[n-1].end()]
                options.append((match.start(), match.end() + words[n-1].end(), _country_after(country_text)))
        before = re.search(r"\b(\w+)\s+$", text[:match.start()])
        if before:
            options.append((before.start(), match.end(), _country_from_adjective(before[1])))
        for start, end, name in options:
            if not name or code == "kanclerz" and name not in ("Niemcy", "Austria"):
                continue
            hits = [c for c in detect_countries(name) if c.name_pl == name]
            if len(hits) != 1:
                continue
            add(start, end, code, hits[0].slug)
            break
    for code, pattern in _FUNCTIONS:
        for match in pattern.finditer(text):
            if any(match.start() < item["end"] and item["start"] < match.end() for item in found):
                continue
            name, start, end = _function_country(text, match)
            hits = [c for c in detect_countries(name) if c.name_pl == name] if name else []
            add(start, end, code, hits[0].slug if len(hits) == 1 else None)
    return sorted(found, key=lambda item: item["start"])
