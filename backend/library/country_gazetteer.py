"""Non-LLM (gazetteer-based) country detection in Polish text.

Rule-based prescreen used by extract_countries_hybrid() in article_tagging.py:
matches country-name word stems against text with Polish diacritics stripped
(via unidecode), so a single ASCII stem catches most case endings —
"ukrain*" matches Ukraina/Ukrainie/Ukrainy/ukraiński alike.

This is a candidate generator, not a topic classifier: it flags every mention
of a country name, including passing references, adjectives, and demonyms. It
deliberately over-matches (short stems can catch unrelated Polish words) since
callers are expected to filter the candidate list further — e.g. with an LLM
confirmation pass (see extract_countries_hybrid() in article_tagging.py) —
rather than treat a gazetteer hit alone as "this country is discussed".

The list of ~190 entries covers UN member/observer states plus a few widely
discussed non-UN entities (Taiwan, Kosovo). It is a closed list — country
name changes are rare, so it does not need LLM upkeep — but it IS an
approximation:
- Multi-word names (e.g. "Wielka Brytania") are matched as adjacent-word
  phrases (words may be separated by whitespace or a hyphen).
- Adjective forms with irregular stems (Niemcy/niemiecki, Włochy/włoski,
  Węgry/węgierski...) get an explicit second stem where curated; smaller
  countries only get the noun-form stem, so adjective-only mentions can be
  missed for those.
- Capitals are NOT matched (many are ambiguous — e.g. Sofia is also a first
  name, Praga is also a Warsaw district) — out of scope for this module.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from unidecode import unidecode

# name_pl, variants: each variant is a sequence of space-separated tokens; a
# token ending in "*" matches as a word stem (\bTOKEN\w*), otherwise as an
# exact word (\bTOKEN\b). Multi-token variants match adjacent words (allowing
# a hyphen between them, e.g. "Papua-Nowa Gwinea").
_COUNTRY_DATA: list[tuple[str, tuple[str, ...]]] = [
    # --- Europa ---
    ("Polska", ("polsk*", "polsc*")),
    (
        "Niemcy",
        (
            "niemc*",
            "niemiec*",
            "republik* federaln* niemiec*",
            "federaln* republik* niemiec*",
            "republice federaln* niemiec*",
        ),
    ),
    ("Francja", ("franc*",)),
    ("Wielka Brytania", ("wielk* brytani*", "brytyj*", "zjednoczon* krolestw*")),
    # Not wlos*: it matched "włosy" (hair).
    ("Włochy", ("wloch*", "wlosk*", "wloscy", "wlosi", "wloszech", "wloszk*")),
    ("Hiszpania", ("hiszpan*",)),
    ("Portugalia", ("portugal*",)),
    ("Holandia", ("holand*", "niderland*")),
    ("Belgia", ("belgi*",)),
    ("Szwajcaria", ("szwajcar*",)),
    ("Austria", ("austri*",)),
    ("Szwecja", ("szwecj*", "szwedz*")),
    ("Norwegia", ("norweg*", "norwesk*")),
    # Not dani*: it matched "Daniel" and "danie".
    ("Dania", ("dania", "danii", "dunsk*", "dunczy*")),
    ("Finlandia", ("finland*", "fins*")),
    ("Islandia", ("island*",)),
    ("Irlandia", ("irland*",)),
    ("Grecja", ("grecj*", "greck*")),
    ("Cypr", ("cypr*",)),
    ("Malta", ("malt*",)),
    ("Czechy", ("czech*", "czesk*")),
    ("Słowacja", ("slowacj*", "slowack*")),
    ("Węgry", ("wegr*", "wegiersk*")),
    ("Rumunia", ("rumun*",)),
    ("Bułgaria", ("bulgar*",)),
    ("Chorwacja", ("chorwac*",)),
    ("Słowenia", ("sloweni*",)),
    ("Bośnia i Hercegowina", ("bosni* i hercegowin*", "bosniack*")),
    ("Serbia", ("serb*",)),
    ("Czarnogóra", ("czarnogor*",)),
    ("Macedonia Północna", ("macedoni* polnocn*", "macedonsk*")),
    ("Albania", ("alban*",)),
    ("Kosowo", ("kosow*",)),
    ("Mołdawia", ("moldaw*",)),
    ("Ukraina", ("ukrain*",)),
    ("Białoruś", ("bialorus*",)),
    ("Litwa", ("litewsk*", "litw*")),
    ("Łotwa", ("lotewsk*", "lotw*")),
    ("Estonia", ("eston*",)),
    ("Rosja", ("rosj*", "rosyj*", "federacj* rosyjsk*")),
    ("Andora", ("andor*",)),
    ("Monako", ("monak*",)),
    ("San Marino", ("san marin*",)),
    ("Liechtenstein", ("liechtenstein*",)),
    ("Watykan", ("watykan*",)),
    ("Luksemburg", ("luksembur*",)),
    # --- Azja ---
    # The full state name (doc #11365); "Republika Chińska" is Taiwan and does not match it.
    ("Chiny", ("chin*", "chinsk* republik* ludow*", "chinsk* republice ludow*", "republik* ludow* chin*",
               "republice ludow* chin*", "chrl")),
    ("Japonia", ("japon*",)),
    ("Korea Południowa", ("kore* poludniow*",)),
    ("Korea Północna", ("kore* polnocn*",)),
    ("Indie", ("indi*", "hindus*")),
    ("Pakistan", ("pakistan*",)),
    ("Bangladesz", ("banglades*",)),
    ("Sri Lanka", ("sri lank*",)),
    ("Nepal", ("nepal*",)),
    ("Bhutan", ("bhutan*",)),
    ("Malediwy", ("maldiw*",)),
    ("Afganistan", ("afganistan*", "afgansk*")),
    ("Iran", ("iran*", "iransk*")),
    ("Irak", ("irak*", "irac*")),
    ("Arabia Saudyjska", ("arabi* saudyjsk*", "saudyjsk*")),
    ("Jemen", ("jemen*",)),
    ("Oman", ("oman*",)),
    ("Zjednoczone Emiraty Arabskie", ("zjednoczon* emirat* arabski*", "emirat* arabski*", "emirat*")),
    ("Katar", ("katar*",)),
    ("Bahrajn", ("bahrajn*", "bahrejn*")),
    ("Kuwejt", ("kuwejt*",)),
    ("Jordania", ("jordani*",)),
    ("Liban", ("liban*",)),
    ("Syria", ("syri*", "syryjsk*")),
    ("Izrael", ("izrael*",)),
    ("Palestyna", ("palestyn*",)),
    ("Turcja", ("turcj*", "tureck*")),
    ("Gruzja", ("gruzj*", "gruzin*")),
    ("Armenia", ("armen*",)),
    ("Azerbejdżan", ("azerbejdzan*",)),
    ("Kazachstan", ("kazachstan*", "kazach*")),
    ("Uzbekistan", ("uzbekistan*", "uzbeck*")),
    ("Turkmenistan", ("turkmenistan*", "turkmen*")),
    ("Tadżykistan", ("tadzykistan*", "tadzyck*")),
    ("Kirgistan", ("kirgistan*", "kirgis*")),
    ("Mongolia", ("mongol*",)),
    ("Tajwan", ("tajwan*",)),
    ("Wietnam", ("wietnam*",)),
    ("Laos", ("laos*", "laotansk*")),
    ("Kambodża", ("kambodz*",)),
    ("Tajlandia", ("tajland*", "tajsk*")),
    ("Mjanma", ("mjanm*", "birm*")),
    ("Malezja", ("malezj*",)),
    ("Singapur", ("singapur*",)),
    ("Indonezja", ("indonezj*",)),
    ("Filipiny", ("filipin*",)),
    ("Brunei", ("brunei*",)),
    ("Timor Wschodni", ("timor* wschodni*",)),
    # --- Afryka ---
    ("Egipt", ("egipt*",)),
    ("Libia", ("libi*", "libijsk*")),
    ("Tunezja", ("tunezj*", "tunezyjsk*")),
    ("Algieria", ("algier*",)),
    ("Maroko", ("marok*", "marokansk*")),
    ("Sahara Zachodnia", ("sahar* zachodni*",)),
    ("Mauretania", ("mauretan*",)),
    ("Mali", ("mali", "malijsk*")),
    ("Niger", ("niger", "nigr*")),
    ("Nigeria", ("nigeri*", "nigeryjsk*")),
    ("Czad", ("czad*",)),
    ("Sudan", ("sudan*",)),
    ("Sudan Południowy", ("sudan* poludniow*",)),
    ("Erytrea", ("erytre*",)),
    ("Dżibuti", ("dzibut*",)),
    ("Etiopia", ("etiop*",)),
    ("Somalia", ("somal*",)),
    ("Kenia", ("keni*", "kenijsk*")),
    ("Uganda", ("ugand*",)),
    ("Tanzania", ("tanzan*",)),
    ("Rwanda", ("rwand*",)),
    ("Burundi", ("burund*",)),
    ("Demokratyczna Republika Konga", ("demokratyczn* republik* kong*", "kongijsk*")),
    ("Republika Konga", ("republik* kong*",)),
    ("Gabon", ("gabon*",)),
    ("Gwinea Równikowa", ("gwine* rownikow*",)),
    ("Kamerun", ("kamerun*",)),
    ("Republika Środkowoafrykańska", ("srodkowoafrykansk*",)),
    ("Benin", ("benin*",)),
    ("Togo", ("togo", "togijsk*")),
    ("Ghana", ("ghan*",)),
    ("Wybrzeże Kości Słoniowej", ("wybrzez* kosci sloniow*", "iworyjsk*")),
    ("Liberia", ("liberi*",)),
    ("Sierra Leone", ("sierr* leone*",)),
    ("Gwinea", ("gwine*",)),
    ("Gwinea Bissau", ("gwine* bissau*",)),
    ("Senegal", ("senegal*",)),
    ("Gambia", ("gambi*",)),
    ("Republika Zielonego Przylądka", ("zielon* przyladk*",)),
    ("Burkina Faso", ("burkin* faso*",)),
    ("Angola", ("angol*",)),
    ("Zambia", ("zambi*",)),
    ("Zimbabwe", ("zimbabwe*",)),
    ("Mozambik", ("mozambik*",)),
    ("Malawi", ("malawi", "malawijsk*")),
    ("Madagaskar", ("madagaskar*",)),
    ("Mauritius", ("mauritius*",)),
    ("Seszele", ("seszel*",)),
    # Not komor*: it matched "komórka" and "komornik".
    ("Komory", ("komory", "komorow", "komoryj*")),
    ("Botswana", ("botswan*",)),
    ("Namibia", ("namibi*",)),
    ("Eswatini", ("eswatini", "suazi*")),
    ("Lesotho", ("lesotho",)),
    ("Republika Południowej Afryki", ("poludniow* afryk*", "rpa", "poludniowoafrykansk*")),
    # --- Ameryki ---
    ("Stany Zjednoczone", ("stan* zjednoczon*", "stan* zjednoczon* ameryk*", "amerykansk*", "usa")),
    ("Kanada", ("kanad*",)),
    ("Meksyk", ("meksyk*",)),
    ("Gwatemala", ("gwatemal*",)),
    ("Belize", ("belize*",)),
    ("Honduras", ("hondura*",)),
    ("Salwador", ("salwador*",)),
    ("Nikaragua", ("nikaragu*",)),
    ("Kostaryka", ("kostaryk*",)),
    ("Panama", ("panam*",)),
    # Exact forms only: kub* matched Kubernetes/kubectl/kubek; kube is deliberately absent
    # because it is both the folded accusative "Kubę" and the Kubernetes shorthand.
    ("Kuba", ("kuba", "kuby", "kubie", "kuban*")),
    ("Jamajka", ("jamajk*",)),
    ("Haiti", ("haiti", "haitansk*")),
    ("Dominikana", ("republik* dominikansk*", "dominikansk*", "dominikan*")),
    ("Bahamy", ("baham*",)),
    ("Barbados", ("barbados*",)),
    ("Trynidad i Tobago", ("trynidad*", "tobago*")),
    ("Antigua i Barbuda", ("antigu*", "barbud*")),
    ("Saint Kitts i Nevis", ("kitts*", "nevis*")),
    ("Dominika", ("dominika", "dominiki", "dominice", "dominike")),
    ("Saint Lucia", ("saint luci*", "lucia*")),
    ("Saint Vincent i Grenadyny", ("vincent*", "grenadyn*")),
    ("Grenada", ("grenad*",)),
    ("Kolumbia", ("kolumbi*",)),
    ("Wenezuela", ("wenezuel*",)),
    ("Gujana", ("gujan*",)),
    ("Surinam", ("surinam*",)),
    ("Ekwador", ("ekwador*",)),
    ("Peru", ("peru", "peruwiansk*")),
    ("Brazylia", ("brazyli*",)),
    ("Boliwia", ("boliwi*",)),
    ("Paragwaj", ("paragwaj*",)),
    ("Chile", ("chile", "chilijsk*")),
    ("Argentyna", ("argentyn*",)),
    ("Urugwaj", ("urugwaj*",)),
    # --- Oceania ---
    ("Australia", ("australi*",)),
    ("Nowa Zelandia", ("now* zeland*", "nowozelandzk*")),
    ("Papua-Nowa Gwinea", ("papu* now* gwine*",)),
    ("Fidżi", ("fidzi", "fidzyjsk*")),
    ("Wyspy Salomona", ("wysp* salomon*",)),
    ("Vanuatu", ("vanuatu*",)),
    ("Samoa", ("samoa*",)),
    ("Tonga", ("tong*",)),
    ("Kiribati", ("kiribati",)),
    ("Tuvalu", ("tuvalu*",)),
    ("Nauru", ("nauru*",)),
    ("Palau", ("palau*",)),
    ("Mikronezja", ("mikronezj*",)),
    ("Wyspy Marshalla", ("wysp* marshall*",)),
]


@dataclass(frozen=True)
class CountryEntry:
    name_pl: str
    slug: str


@dataclass(frozen=True)
class CountryPattern:
    regex: re.Pattern
    fixed_chars: int
    stem_tokens: int
    # characters before the `*` of the LAST token, None when that token is an exact word
    last_stem_len: int | None = None

    def fullmatch_with_suffix_limit(self, mention: str) -> bool:
        """Match a complete mention while allowing at most 4 chars per stem suffix."""
        if self.regex.fullmatch(mention) is None:
            return False
        mention_chars = len(re.sub(r"[\s-]+", "", mention))
        return mention_chars - self.fixed_chars <= 4 * self.stem_tokens


def _slug(name_pl: str) -> str:
    """Slug w konwencji article_tagging.extract_countries_with_llm (kraj-<slug>)."""
    ascii_name = unidecode(name_pl).lower()
    ascii_name = re.sub(r"[^a-z0-9\s-]", "", ascii_name)
    return re.sub(r"\s+", "-", ascii_name.strip())


def _compile_variant(variant: str) -> CountryPattern:
    parts = []
    fixed_chars = 0
    stem_tokens = 0
    last_stem_len = None
    for token in variant.split():
        if token.endswith("*"):
            fixed = token[:-1]
            parts.append(r"\b" + re.escape(fixed) + r"\w*")
            fixed_chars += len(fixed)
            stem_tokens += 1
            last_stem_len = len(fixed)
        else:
            parts.append(r"\b" + re.escape(token) + r"\b")
            fixed_chars += len(token)
            last_stem_len = None
    return CountryPattern(
        regex=re.compile(r"[\s-]+".join(parts)),
        fixed_chars=fixed_chars,
        stem_tokens=stem_tokens,
        last_stem_len=last_stem_len,
    )


# A stem matches any ending (`\w*`): "afganistan*" catches Afganistanem and afgańskiego, but also
# "Afganistanopodobny" (a comparison) or "afganistanizacja" (a process) — words ABOUT something
# else that happen to start with the country's stem. Such a word is not a mention of the country.
# A length limit on the ending cannot tell them apart (the stems are short: "rosj*" must accept
# "rosyjskich"), so only these derivational markers, searched in the ending after the stem, count.
_DERIVED_ENDING = re.compile(r"podobn|izacj|izowa|centryczn")


# Names (and adjectives) of former states that contain a present country's stem (folded text).
_FORMER_STATE_COMPOUND = re.compile(r"\b(?:czecho[\s-]?slowa\w*|(?:austro|austriacko)[\s-]+weg\w*)")


def _is_derived_word(pattern: CountryPattern, matched: str) -> bool:
    """True when the ending after the pattern's last stem carries a derivational marker."""
    if pattern.last_stem_len is None:
        return False
    last_word = re.split(r"[\s-]+", matched)[-1]
    return _DERIVED_ENDING.search(last_word[pattern.last_stem_len:]) is not None


def _valid_spans(pattern: CountryPattern, text: str, start: int = 0) -> list[tuple[int, int]]:
    """Spans of `pattern` in a folded text that are real mentions (not derived words or parts of the name of a
    state that no longer exists: "Austro-Węgry" is not Węgry, "Czechosłowacja" is not Czechy).

    The one filter behind detect_countries(), count_country_mentions() and mention_snippets().
    """
    former = [match.span() for match in _FORMER_STATE_COMPOUND.finditer(text)]
    return [
        match.span()
        for match in pattern.regex.finditer(text, start)
        if not _is_derived_word(pattern, match.group())
        and not any(begin < match.end() and match.start() < end for begin, end in former)
    ]


@lru_cache(maxsize=1)
def _compiled_countries() -> tuple[tuple[CountryEntry, tuple[CountryPattern, ...]], ...]:
    compiled = []
    for name_pl, variants in _COUNTRY_DATA:
        entry = CountryEntry(name_pl=name_pl, slug=_slug(name_pl))
        patterns = tuple(_compile_variant(v) for v in variants)
        compiled.append((entry, patterns))
    return tuple(compiled)


@lru_cache(maxsize=1)
def _slug_to_name_map() -> dict[str, str]:
    return {entry.slug: entry.name_pl for entry, _ in _compiled_countries()}


def slug_to_name(slug: str) -> str | None:
    """Kanoniczna polska nazwa kraju dla danego sluga (odwrotność _slug()), albo None."""
    return _slug_to_name_map().get(slug)


def country_tag_for(mention: str) -> str | None:
    """The ``kraj-<slug>`` document tag for a mention that is a country in full, else None."""
    name = canonical_country_name(mention)
    return f"kraj-{_slug(name)}" if name else None


def canonical_country_name(mention: str) -> str | None:
    """Return the canonical Polish country name when one mention matches in full.

    Unlike detect_countries(), this does not search inside a larger fragment:
    every gazetteer pattern must consume the complete normalized mention. This
    makes it safe for NER normalization ("polskiej" -> "Polska") without
    treating an arbitrary sentence containing a country as the entity itself.
    """
    normalized = unidecode(mention).strip().lower()
    if not normalized:
        return None
    matches = {
        entry.name_pl
        for entry, patterns in _compiled_countries()
        if any(pattern.fullmatch_with_suffix_limit(normalized) for pattern in patterns)
    }
    return next(iter(matches)) if len(matches) == 1 else None


# Keep these spellings outside the public gazetteer: entity_sense_classifier.
# candidate_country() delegates exact gazetteer hits to another path, which
# does not handle persName. Only country prefixes before a surname use these.
_OBLIQUE_PREFIX_ONLY_FORMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Salwador", ("salvadoru*",)),
)


@lru_cache(maxsize=1)
def _compiled_oblique_prefix_only_forms() -> tuple[tuple[str, tuple[CountryPattern, ...]], ...]:
    return tuple(
        (country, tuple(_compile_variant(variant) for variant in variants))
        for country, variants in _OBLIQUE_PREFIX_ONLY_FORMS
    )


def strip_leading_oblique_country(text: str) -> tuple[str, str, int] | None:
    """Return (remainder, country_name_pl, words_taken) for an oblique prefix."""
    words = text.split()
    for take in range(min(3, len(words) - 1), 0, -1):
        prefix = " ".join(words[:take])
        country = canonical_country_name(prefix)
        if country is None:
            normalized = unidecode(prefix).casefold()
            country = next(
                (
                    name for name, patterns in _compiled_oblique_prefix_only_forms()
                    if any(pattern.fullmatch_with_suffix_limit(normalized) for pattern in patterns)
                ),
                None,
            )
        if country is None or unidecode(prefix).casefold() == unidecode(country).casefold():
            continue
        if all(word[0].isupper() for word in words[take:]):
            return " ".join(words[take:]), country, take
    return None


def strip_country_edge(text: str) -> tuple[str, str] | None:
    """Split off a leading or trailing country mention glued onto `text` by a
    NER span-boundary error, returning (remainder, country_name_pl).

    Real case (doc #9394): "...masakrę w Al-Faszirze Emiraty miały jednak
    zwiększyć dostawy broni." is missing the comma/period between two clauses
    ("...w Al-Faszirze." / "Emiraty miały...") — spaCy merges the adjacent
    capitalized words into one geogName span "Al-Faszirze Emiraty". Neither
    canonical_country_name() nor a city/geo-feature gazetteer matches the
    whole string, so it never gets canonicalized, and the geocoder correctly
    fails on the garbage — but nothing ever separates the two halves back
    out. This checks whether the first/last 1-4 words of `text` are, on
    their own, a complete country mention; if so, the rest is a plausible
    standalone place name worth a canonicalization + geocoding retry.

    Longest match wins (checked before shorter ones) so a full multi-word
    country name is preferred over a shorter false-positive within it.
    Returns None when no edge matches a country, or nothing is left over on
    the other side (the whole text being a country is `_is_country()`'s job
    in place_verification.py, not this).
    """
    words = text.split()
    if len(words) < 2:
        return None
    max_take = min(4, len(words) - 1)
    for take in range(max_take, 0, -1):
        country = canonical_country_name(" ".join(words[-take:]))
        if country is not None:
            remainder = " ".join(words[:-take]).strip(" ,-")
            if remainder:
                return remainder, country
    for take in range(max_take, 0, -1):
        country = canonical_country_name(" ".join(words[:take]))
        if country is not None:
            remainder = " ".join(words[take:]).strip(" ,-")
            if remainder:
                return remainder, country
    return None


def mention_snippets(
    text: str, entries: list[CountryEntry], *, start: int = 0, per_country: int = 2, width: int = 160,
) -> dict[str, list[str]]:
    """{name_pl: up to `per_country` text fragments around mentions at or after offset `start`}.

    Lets a caller that shows an LLM only the beginning of a long text also show the context of countries
    first mentioned further on. Matching runs on a length-preserving folded copy (like
    place_mention_gazetteer), so match offsets map straight back to the original text.
    """
    wanted = {entry.slug for entry in entries}
    folded = "".join((unidecode(char) or char)[:1] for char in text.lower())
    found: dict[str, list[str]] = {}
    for entry, patterns in _compiled_countries():
        if entry.slug not in wanted:
            continue
        spans = sorted(span for pattern in patterns for span in _valid_spans(pattern, folded, start))
        snippets: list[str] = []
        last_end = -1
        for begin, end in spans:
            if begin < last_end:
                continue
            snippets.append(" ".join(text[max(0, begin - width):end + width].split()))
            last_end = end + width
            if len(snippets) >= per_country:
                break
        if snippets:
            found[entry.name_pl] = snippets
    return found


def detect_countries(text: str) -> list[CountryEntry]:
    """Zwróć kraje, których nazwa/przymiotnik/mieszkaniec pojawia się w tekście — bez LLM.

    Dopasowanie działa na tekście znormalizowanym (bez polskich znaków
    diakrytycznych, małe litery). To generator kandydatów, nie klasyfikator
    tematyczny — patrz docstring modułu odnośnie ograniczeń i celowego
    nadmiarowego dopasowania.
    """
    normalized = unidecode(text).lower()
    found = [
        entry
        for entry, patterns in _compiled_countries()
        if any(_valid_spans(pattern, normalized) for pattern in patterns)
    ]
    return sorted(found, key=lambda e: e.name_pl)


def count_country_mentions(text: str) -> list[tuple[CountryEntry, int]]:
    """Kraje wraz z liczbą dopasowań w tekście (malejąco, potem alfabetycznie) — bez LLM."""
    normalized = unidecode(text).lower()
    counted = []
    for entry, patterns in _compiled_countries():
        # A full name and its adjective variant may cover the same mention.
        spans = sorted(span for pattern in patterns for span in _valid_spans(pattern, normalized))
        total = 0
        last_end = -1
        for begin, end in spans:
            if begin >= last_end:
                total += 1
            last_end = max(last_end, end)
        if total:
            counted.append((entry, total))
    return sorted(counted, key=lambda item: (-item[1], item[0].name_pl))
