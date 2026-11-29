"""Conservative, adjacent Polish office/country mentions; no network or LLM."""
import re

from unidecode import unidecode

from library.country_gazetteer import canonical_country_name, detect_countries

VOCABULARY = {
    "premier": ("Premier", True, "P6"),
    "prezydent": ("Prezydent", True, "P35"),
    "kanclerz": ("Kanclerz", True, "P6"),
    "us_secretary_of_defense": ("Sekretarz obrony USA", False, "P1308"),
}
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


_EXCLUDED = re.compile(
    r"(?:\b(?:był\w*|przyszł\w*|niedoszł\w*|zastępc\w*)\s+|\bex[- ]|\bkandydat\w*\s+na\s+)$", re.I)


def sentence_at(text, start, end):
    # Do not split the abbreviation in '1945 r.' from the rest of its sentence.
    boundaries = list(re.finditer(r"(?<!\br)[.!?](?:\s+|$)|\n\s*\n", text))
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
    return sorted(found, key=lambda item: item["start"])
