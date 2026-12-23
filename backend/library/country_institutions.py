"""State institutions whose name is shared by many countries ("MSZ", "Ministerstwo Obrony", "rząd").

One organization per (institution, country): "Ministerstwo Obrony (Rosja)". The country is decided
per mention, in this order:

1. the country named after the institution ("Ministerstwo Obrony Rosji", "MSZ USA"),
2. the country adjective next to it ("rosyjskie MSZ", "brytyjski wywiad"),
3. only for institutions that are names (ministries, departments, named courts): the latest mention of
   the same institution with a country, earlier in the same chapter.
4. for still unresolved institutions in public documents, contextual LLM confirmation
   among countries mentioned in that chapter, with an explicit uncertain outcome. At most
   40 unqualified common-noun mentions per chapter are candidates for this step.

A name without any of these stays "… (kraj nieustalony)", without a registry link. A common noun
("rząd", "policja") still without a country after resolution is ignored. Mentions are stored
as quoted ``scoped_mentions``, never as row variants or global aliases: the same "MSZ" belongs
to different countries in one text.
A mention with another qualifier ("Ministerstwo Obrony Talibów", "europejski parlament") is left to NER.
An explicit "holenderski wywiad wojskowy MIVD" is one mention of MIVD and is left out of
the generic country-level "Wywiad" detector. The descriptive surface stays document-local.
"""

import re
from dataclasses import dataclass

from unidecode import unidecode

from library.country_gazetteer import canonical_country_name, detect_countries
from library.org_bare_heads import _snippet
from library.org_descriptors import identity_variants
from library.transcript_chapter_boundaries import parse_sections

UNKNOWN_COUNTRY = "kraj nieustalony"
# A bare name inherits the country only from a mention this close (a headingless transcript is one "chapter").
CONTEXT_DISTANCE = 3000
MAX_COMMON_NOUN_CANDIDATES = 40
_MIVD_DESCRIPTION = r"(?i:holenderski(?:ego|emu|m)?\s+wywiad(?:u|owi|em)?\s+wojskow(?:y|ego|emu|ym))"
_MIVD_FULL = re.compile(rf"(?<![\w-]){_MIVD_DESCRIPTION}\s+(?:MIVD|\(MIVD\))(?![\w-])")
_MIVD_MENTION = re.compile(rf"{_MIVD_FULL.pattern}|(?<![\w-])MIVD(?![\w-])")


def fold_mivd_mentions(groups, text):
    """Use the explicit description plus acronym as one mention of MIVD."""
    if not _MIVD_FULL.search(text):
        return
    names = {"mivd"}
    mentions = [match.group() for match in _MIVD_MENTION.finditer(text)]
    descriptions = list(dict.fromkeys(form for form in mentions if form != "MIVD"))
    names.update(form.casefold() for form in descriptions)
    for key, group in list(groups.items()):
        forms = identity_variants(group) or [key[1]]
        if key[0] in {"orgName", "geogName", "placeName"} and all(
            form.casefold() in names for form in forms
        ):
            del groups[key]
    groups["orgName", "MIVD"] = {
        "count": len(mentions), "variants": ["MIVD", *descriptions], "descriptor_variants": descriptions,
    }


@dataclass(frozen=True)
class Institution:
    key: str
    canonical: str
    pattern: re.Pattern
    named: bool = True  # a proper name: kept without a country and may take it from the chapter
    organization_type: str = "state_body"
    parent_key: str | None = None  # the institution of the same country it is a part of


def _p(pattern, flags=re.IGNORECASE):
    return re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", flags)


_MINISTRY = r"ministerst(?:wo|wa|wu|wem|wie)"
_RESORT = r"resort(?:u|owi|em)?"
_DEPARTMENT = r"departament(?:u|owi|em)?"
_ANTITERRORIST = r"antyterrorystyczn(?:a|ej|ą)"
# (key, canonical portfolio, portfolio regex, also "resort …")
_PORTFOLIOS = (
    ("foreign", "Spraw Zagranicznych", r"spraw\s+zagranicznych", r"dyplomacji|spraw\s+zagranicznych"),
    ("interior", "Spraw Wewnętrznych", r"spraw\s+wewnętrznych(?:\s+i\s+administracji)?", r"spraw\s+wewnętrznych"),
    ("defence", "Obrony", r"obrony(?:\s+narodowej)?", r"obrony(?:\s+narodowej)?"),
    ("finance", "Finansów", r"finansów", r"finansów"),
    ("trade", "Handlu", r"handlu", r"handlu"),
    ("justice", "Sprawiedliwości", r"sprawiedliwości", r"sprawiedliwości"),
    ("health", "Zdrowia", r"zdrowia", r"zdrowia"),
    ("economy", "Gospodarki", r"gospodarki", r"gospodarki"),
    ("energy", "Energii", r"energii", r"energii"),
    ("security", "Bezpieczeństwa", r"bezpieczeństwa(?:\s+państwowego|\s+państwa)?", None),
    ("intelligence", "Wywiadu", r"wywiadu", None),
    ("education", "Edukacji", r"edukacji", r"edukacji"),
    ("agriculture", "Rolnictwa", r"rolnictwa", r"rolnictwa"),
    ("treasury", "Skarbu", r"skarbu", None),
    ("culture", "Kultury", r"kultury", None),
    ("transport", "Transportu", r"transportu", r"transportu"),
)
_ABBREVIATIONS = {
    "foreign": r"[Mm]SZ(?:-?(?:u|em|ecie|etu))?",
    "defence": r"MON(?:-?(?:u|em|ie))?",
    "interior": r"MSW(?:-?(?:u|em|ie))?",
}
_DEPARTMENTS = (
    ("defence", "Obrony", r"obrony"), ("justice", "Sprawiedliwości", r"sprawiedliwości"),
    ("treasury", "Skarbu", r"skarbu"), ("energy", "Energii", r"energii"), ("trade", "Handlu", r"handlu"),
    ("health", "Zdrowia", r"zdrowia"), ("war", "Wojny", r"wojny"),
    ("homeland", "Bezpieczeństwa Krajowego", r"bezpieczeństwa\s+krajowego"),
)


def _institutions():
    found = []
    for key, name, portfolio, resort in _PORTFOLIOS:
        canonical = f"Ministerstwo {name}"
        alternatives = [rf"{_MINISTRY}\s+{portfolio}"]
        if resort:
            alternatives.append(rf"{_RESORT}\s+(?:{resort})")
        found.append(Institution(key, canonical, _p("|".join(alternatives))))
        if key in _ABBREVIATIONS:  # case-sensitive: "MON" is not "mon"
            found.append(Institution(key, canonical, _p(_ABBREVIATIONS[key], 0)))
    for key, name, portfolio in _DEPARTMENTS:
        found.append(Institution(f"department_{key}", f"Departament {name}", _p(rf"{_DEPARTMENT}\s+{portfolio}")))
    found += [
        Institution("supreme_court", "Sąd Najwyższy",
                    _p(r"(?:sąd|sądu|sądowi|sądem|sądzie)\s+najwyższ(?:y|ego|emu|ym)")),
        Institution("constitutional_court", "Trybunał Konstytucyjny",
                    _p(r"trybuna(?:ł|łu|łowi|łem|le)\s+konstytucyjn(?:y|ego|emu|ym)")),
        # Leave title-cased names with a place qualifier ("Dwór Królewski w Warszawie") to NER.
        Institution("royal_court", "Dwór królewski",
                    _p(r"(?:dwór|dwor(?:u|owi|em|ze))\s+"
                       r"(?!(?-i:K)\w+\s+(?:w|we)\s+(?-i:[A-ZĄĆĘŁŃÓŚŹŻ]))królewsk(?:i|iego|iemu|im)")),
        Institution("royal_family", "Rodzina królewska",
                    _p(r"rodzin(?:a|y|ie|ę|ą)\s+królewsk(?:a|iej|ą|ie|ich|im|imi)"
                       r"(?!\s+(?:w|we)\s+(?-i:[A-ZĄĆĘŁŃÓŚŹŻ]))"),
                    named=False, organization_type="other"),
        Institution("shadow_cabinet", "Gabinet cieni",
                    _p(r"(?:gabinet(?:u|owi|em)?|gabinecie)\s+cieni"), named=False, organization_type="other"),
        Institution("government", "Rząd", _p(r"rząd(?:u|owi|em|zie)?"), named=False),
        # "senat" is also a university or a Roman body: only with a country ("Senat Filipin", "filipiński senat").
        Institution("senate", "Senat", _p(r"senat(?:u|owi|em)?|senacie"), named=False),
        Institution("parliament", "Parlament", _p(r"parlament(?:u|owi|em)?|parlamencie"), named=False),
        Institution("prosecutor", "Prokuratura", _p(r"prokuratur(?:a|y|ze|ę|ą)(?:\s+generaln(?:a|ej|ą))?"), named=False),
        Institution("police", "Policja", _p(r"policj(?:a|i|ę|ą)"), named=False),
        Institution("antiterrorist_police", "Policja antyterrorystyczna",
                    _p(rf"policj(?:a|i|ę|ą)\s+{_ANTITERRORIST}|{_ANTITERRORIST}\s+policj(?:a|i|ę|ą)"),
                    named=False, parent_key="police"),
        Institution("special_services", "Służby specjalne",
                    _p(r"służb(?:y|om|ami|ach)?\s+(?:specjaln|wywiadowcz)(?:e|ych|ym|ymi)"),
                    named=False, organization_type="intelligence_service"),
        # "wywiad" is also an interview: no "w wywiadzie"/"wywiadem", and not "wywiadu dla …/z …".
        Institution("intelligence_agency", "Wywiad", _p(r"wywiad(?:u|owi)?(?!\s+(?:dla|z|ze)\b)"),
                    named=False, organization_type="intelligence_service"),
        Institution("counterintelligence", "Kontrwywiad", _p(r"kontrwywiad(?:u|owi|em)?"),
                    named=False, organization_type="intelligence_service"),
    ]
    return tuple(found)


INSTITUTIONS = _institutions()
_BY_KEY = {institution.key: institution for institution in INSTITUTIONS}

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
_ENDINGS = r"(?:i|ie|a|iego|iej|iemu|im|imi|ich)"
_ADJECTIVES = [(re.compile(rf"(?:{stems}){_ENDINGS}"), name) for name, stems in _ADJECTIVE_STEMS.items()]
# Forms the country gazetteer does not resolve.
_GENITIVES = {
    "federacji rosyjskiej": "Rosja", "chrl": "Chiny", "chinskiej republiki ludowej": "Chiny",
    "zea": "Zjednoczone Emiraty Arabskie", "zjednoczonych emiratow": "Zjednoczone Emiraty Arabskie",
    "wegier": "Węgry", "bahrajnu": "Bahrajn", "bahrainu": "Bahrajn",
}
_INDECLINABLE = {"chile", "peru", "kongo", "usa", "rpa", "chrl", "zea", "izrael"}
# Adjectives that make it another institution than a national one.
_OTHER_ADJECTIVES = re.compile(r"(?:europejsk|unijn|regionaln|lokaln|sowieck|radzieck|talibsk|palestynsk)\w*")
_BETWEEN = re.compile(r"(?:federaln|narodow|centraln)\w*")
_WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")


def _from_adjective(word):
    folded = unidecode(word).casefold()
    return next((name for pattern, name in _ADJECTIVES if pattern.fullmatch(folded)), None)


def _genitive_country(phrase):
    folded = unidecode(phrase).casefold()
    if folded in _GENITIVES:
        return _GENITIVES[folded]
    if phrase.endswith(("ę", "ą")):  # an object of the sentence, not "ministry of …"
        return None
    name = canonical_country_name(phrase)
    # A nominative ("… rząd Polska …") is the next phrase, not the owner.
    if name and unidecode(name).casefold() == folded and folded not in _INDECLINABLE:
        return None
    return name


def _country_after(text, end):
    """(country, end of the phrase, blocked) for the words right after the institution."""
    words, position = [], end
    while len(words) < 4:
        match = re.compile(r"[ \t\r\n]+([^\W\d_]+(?:-[^\W\d_]+)*)").match(text, position)
        if not match:
            break
        words.append(match)
        position = match.end()
    for count in range(len(words), 0, -1):
        start, stop = words[0].start(1), words[count - 1].end()
        if not text[start].isupper():
            break
        name = _genitive_country(" ".join(text[start:stop].split()))
        if name:
            return name, stop, False
    if words:
        first = words[0][1]
        # "Ministerstwo Obrony Talibów": another body.
        if first[0].isupper() and canonical_country_name(first) is None:
            return None, end, True
    return None, end, False


def _country_before(text, start):
    """(country, start of the phrase, blocked) for the adjective right before the institution."""
    before = text[max(0, start - 80):start]
    offset = start - len(before)
    words = list(_WORD.finditer(before))
    if not words or before[words[-1].end():].strip():
        return None, start, False
    index = len(words) - 1
    if _BETWEEN.fullmatch(unidecode(words[index][0]).casefold()) and index:
        if not before[words[index - 1].end():words[index].start()].strip():
            index -= 1
    word = words[index][0]
    if _OTHER_ADJECTIVES.fullmatch(unidecode(word).casefold()):
        return None, start, True
    country = _from_adjective(word)
    if not country:
        return None, start, False
    # "rosyjskie i chińskie MSZ" names two.
    if index >= 2 and words[index - 1][0] in ("i", "oraz") and _from_adjective(words[index - 2][0]):
        return None, start, True
    return country, offset + words[index].start(), False


def _trailing_adjective(text, end):
    """"wywiad brytyjski," — the adjective after the noun, only when nothing follows that it could describe."""
    match = re.match(r"[ \t]+([^\W\d_]+)(?=\s*(?:[,.;:!?)]|$))", text[end:])
    country = _from_adjective(match[1]) if match else None
    return (country, end + match.end()) if country else (None, end)


def find_mentions(text):
    """Institution mentions of one chapter body, in order, with the country each one shows by itself."""
    found = []
    for institution in INSTITUTIONS:
        for match in institution.pattern.finditer(text):
            start, end = match.span()
            country, stop, blocked = _country_after(text, end)
            adjective, begin, other = _country_before(text, start)
            if country:
                begin, blocked = start, False
            elif adjective and not other:
                country, stop = adjective, end
                blocked = False
            else:
                begin, blocked = start, blocked or other
                if not blocked and not institution.named:
                    country, stop = _trailing_adjective(text, end)
                else:
                    stop = end
            if institution.key == "intelligence_agency" and _MIVD_FULL.match(text, begin):
                continue
            found.append({"institution": institution, "start": begin, "end": stop, "head": (start, end),
                          "country": country, "blocked": blocked})
    return sorted(_without_parts(found), key=lambda item: item["head"])


def _without_parts(found):
    """"policja antyterrorystyczna" is one mention of that unit, not also one of "policja"."""
    covered = [(item["institution"].parent_key, *item["head"]) for item in found if item["institution"].parent_key]
    return [item for item in found if not any(
        item["institution"].key == key and start <= item["head"][0] and item["head"][1] <= end
        for key, start, end in covered)]


def parse_name(name, *, allow_bare_for=()):
    """(Institution, country or None) when the WHOLE string is one institution mention, else None."""
    text = " ".join((name or "").split())
    for mention in find_mentions(text):
        start, end = mention["start"], mention["end"]
        if start == 0 and end == len(text) and not mention["blocked"]:
            institution = mention["institution"]
            if mention["country"] or institution.named or institution.key in allow_bare_for:
                return institution, mention["country"]
    return None


def entity_name(canonical, country):
    return f"{canonical} ({country or UNKNOWN_COUNTRY})"


def country_slug(country):
    return next((entry.slug for entry in detect_countries(country) if entry.name_pl == country), None)


def _inside_longer_name(body, mention, longer_names):
    """A mention lying inside a longer organization name ("MBP w Pekinie") belongs to that name."""
    start, end = mention["start"], mention["end"]
    for name in longer_names:
        if len(name) <= end - start:
            continue
        index = body.find(name, max(0, end - len(name)))
        if 0 <= index <= start:
            return True
    return False


def detect_institutions(text, *, resolve_unknown=None, organization_names=()):
    """{entity name: {institution, country, mentions: [{form, quote}], explicit_forms}} for the whole text."""
    entities = {}
    # Only names that are not an institution mention themselves and hold a single one ("MSZ i MON" holds two).
    longer_names = [
        name for name in dict.fromkeys(organization_names)
        if parse_name(name) is None and len(find_mentions(name)) == 1
    ]
    for section in parse_sections(text):
        body = section.body
        latest = {}
        resolved = []
        common_noun_candidates = 0
        for mention in find_mentions(body):
            if _inside_longer_name(body, mention, longer_names):
                continue
            institution, country = mention["institution"], mention["country"]
            position = mention["head"][0]
            if mention["blocked"]:
                latest.pop(institution.key, None)
                continue
            explicit = country is not None
            if explicit:
                latest[institution.key] = (country, position)
            elif not institution.named:
                if resolve_unknown is None or common_noun_candidates >= MAX_COMMON_NOUN_CANDIDATES:
                    continue
                common_noun_candidates += 1
            else:
                previous = latest.get(institution.key)
                if previous and position - previous[1] <= CONTEXT_DISTANCE:
                    country = previous[0]
                    latest[institution.key] = (country, position)
            resolved.append({**mention, "country": country, "explicit": explicit})
        if resolve_unknown is not None:
            unknown = [mention for mention in resolved if mention["country"] is None]
            if unknown:
                countries = resolve_unknown(section, unknown)
                for mention, country in zip(unknown, countries, strict=True):
                    mention["country"] = country
        for mention in resolved:
            institution, country = mention["institution"], mention["country"]
            if country is None and not institution.named:
                continue
            start, end = mention["start"], mention["end"]
            name = entity_name(institution.canonical, country)
            entry = entities.setdefault(name, {"institution": institution, "country": country,
                                               "mentions": [], "explicit_forms": []})
            form = " ".join(body[start:end].split())
            evidence = {"form": form, "quote": _snippet(body, start, end, 30)}
            if "prompt_version" in mention:
                evidence["prompt_version"] = mention["prompt_version"]
            entry["mentions"].append(evidence)
            if mention["explicit"] and form not in entry["explicit_forms"]:
                entry["explicit_forms"].append(form)
    return entities


def extract_institutions(groups, text, *, document_id=None, document_type=None, is_private=True):
    """Detect institutions in ``text`` and remove the NER orgName groups they replace.

    A group is replaced only when every one of its spellings is such a mention; anything longer or
    differently qualified ("Główny Zarząd Wywiadu Ministerstwa Obrony Ukrainy") stays with NER.
    """
    from functools import cache, partial

    from library.country_institution_context import TASK, classify_institution_countries
    from library.prompt_templates import load_active_prompt
    from library.org_ambiguous_words import PUBLIC_DOCUMENT_TYPES

    resolve_unknown = None
    if is_private is False and getattr(document_type, "name", document_type) in PUBLIC_DOCUMENT_TYPES:
        resolve_unknown = partial(
            classify_institution_countries, document_id=document_id, get_template=cache(partial(load_active_prompt, TASK, TASK)),
        )
    organization_names = [
        form for key, group in groups.items() if key[0] == "orgName"
        for form in (identity_variants(group) or [key[1]])
    ]
    entities = detect_institutions(text, resolve_unknown=resolve_unknown, organization_names=organization_names)
    detected = {entry["institution"].key for entry in entities.values()}
    for key, group in list(groups.items()):
        if key[0] != "orgName" or group.get("manual"):
            continue
        parsed = [parse_name(form, allow_bare_for=("royal_family", "antiterrorist_police"))
                  for form in (identity_variants(group) or [key[1]])]
        if all(item and item[0].key in detected for item in parsed):
            del groups[key]
    return entities


def resolve_institution_organization(session, name, entry):
    """The registry organization of (institution, country), created with its country tie when missing.

    A newly created part of another institution also gets a confirmed "czesc_organizacji" relation to the
    parent of the same country. Existing organizations are left as they are, so a removed relation stays removed.
    """
    from library.entity_relations_service import manual_create
    from library.db.models import Organization, OrganizationCountry
    from library.organization_registry import resolve_alias

    organization = resolve_alias(session, name)
    if organization is not None:
        return organization
    organization = Organization(canonical_name=name, organization_type=entry["institution"].organization_type)
    session.add(organization)
    session.flush()
    slug = country_slug(entry["country"])
    if slug:
        session.add(OrganizationCountry(organization_id=organization.id, country_slug=slug, relation="based_in"))
        session.flush()
    parent = _BY_KEY.get(entry["institution"].parent_key)
    if parent and entry["country"]:
        whole = resolve_institution_organization(
            session, entity_name(parent.canonical, entry["country"]),
            {"institution": parent, "country": entry["country"]})
        manual_create(session, {"type": "organization", "id": organization.id}, "czesc_organizacji",
                      {"type": "organization", "id": whole.id})
    return organization
