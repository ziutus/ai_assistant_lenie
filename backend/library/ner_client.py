"""HTTP client for the internal NER microservice (ner_service/, spaCy pl_core_news_lg).

Service URL comes from config (NER_SERVICE_URL), default matches the container
name on the Docker network. The service is internal-only (no auth) — see
ner_service/README.md. All failures degrade to an empty result with a warning:
entity extraction is an enhancement, never a reason to fail a pipeline.

Integration plan: docs/ner-integration-plan.md.
"""

import logging
import re
from bisect import bisect_left, bisect_right
from collections import Counter

import requests
from unidecode import unidecode

from library.city_gazetteer import canonical_city_name
from library.country_gazetteer import canonical_country_name, strip_leading_oblique_country
from library.ethnic_groups import ETHNIC_GROUP_TYPE, annotate_ethnic_groups, is_collective_subject
from library.geo_feature_gazetteer import canonical_geo_feature_name
from library.geopolitical_region_gazetteer import canonical_geopolitical_region_name
from library.historical_state_gazetteer import canonical_historical_state_name, find_historical_states
from library.region_gazetteer import canonical_region_name
from library.ner_normalization import (
    canonical_country_for_demonym_pattern,
    canonical_country_for_surface,
    is_non_place_demonym,
    is_rejected_surface_lemma_pair,
    load_ner_normalization_rules,
    normalize_ner_text,
    strip_content_markers,
    strip_markdown_emphasis,
    strip_wrapping_quotes,
)
from library.person_mention_gazetteer import restore_sisi_mentions
from library.organization_mention_gazetteer import restore_ice_mentions

logger = logging.getLogger(__name__)

DEFAULT_NER_SERVICE_URL = "http://lenie-ner-service:8090"

# Persisted labels include ethnic groups supplied by the backend vocabulary.
ENTITY_TYPES = ("persName", "orgName", "geogName", "placeName", ETHNIC_GROUP_TYPE)

# First /ner call after a container restart loads the model (up to ~90s on the
# NAS Celeron — see ner_service/README.md); later calls are sub-second.
REQUEST_TIMEOUT_S = 120

# Keep single requests to the CPU-only service bounded (spaCy's own limit is
# 1M chars). Longer texts are extracted in windows of this size — see
# _iter_windows(); a 1.5M-char book used to be silently truncated to the
# first window, so persons unique to late chapters never became entities.
MAX_TEXT_CHARS = 200_000

# Total cap across all windows — bounds worst-case NER time on the NAS Celeron
# (~1-2 min per window) for pathologically long inputs.
MAX_TEXT_TOTAL = 2_000_000

# When cutting a window, back up to the nearest whitespace within this many
# chars so a name straddling the boundary isn't split in half.
WINDOW_BOUNDARY_BACKTRACK = 200


# Closed list of truncated country spans recoverable from the next source word.
_COUNTRY_SPAN_EXTENSIONS = (
    (re.compile(r"arabi[aeio]"), re.compile(r"saudyjsk[a-z]*"), "Arabia Saudyjska"),
)


def _extend_country_span(entity: dict, window: str) -> dict:
    """Repair known cuts using offsets relative to the exact text sent to NER."""
    if entity.get("label") not in COUNTRY_CHECK_TYPES:
        return entity
    start, end = entity.get("start"), entity.get("end")
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(window):
        return entity
    surface = entity.get("text") or ""
    for bare_pattern, next_pattern, lemma in _COUNTRY_SPAN_EXTENSIONS:
        if not bare_pattern.fullmatch(unidecode(surface).lower()):
            continue
        following = re.match(r"\s+([^\W\d_]+)", window[end:])
        if following and next_pattern.fullmatch(unidecode(following.group(1)).lower()):
            return {**entity, "text": surface + following.group(0),
                    "lemma": lemma, "end": end + following.end()}
    return entity


# Compass combining forms that spaCy cuts off from the rest of a hyphenated name:
# "Azji Południowo-wschodniej" arrives as the entity "Azji Południowo" (doc #11263), so
# "Stowarzyszenia Narodów Azji Południowo-wschodniej" never reached the organization registry.
# A closed list on purpose (like _COUNTRY_SPAN_EXTENSIONS): extend it only with a measured case.
_HYPHEN_COMPOUND_HEADS = frozenset({"poludniowo", "polnocno", "wschodnio", "zachodnio", "srodkowo"})
_HYPHEN_TAIL = re.compile(r"-[^\W\d_]+")


def _extend_hyphenated_span(entity: dict, window: str) -> dict:
    """Take the lower-case word after the hyphen into an entity cut right before it."""
    start, end = entity.get("start"), entity.get("end")
    if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(window):
        return entity
    surface = entity.get("text") or ""
    words = surface.split()
    if not words or unidecode(words[-1]).lower() not in _HYPHEN_COMPOUND_HEADS:
        return entity
    tail = _HYPHEN_TAIL.match(window, end)
    if tail is None:
        return entity
    lemma = entity.get("lemma") or ""
    # The lemma keeps the same cut ("... Azji Południowo"): continue it with the hyphenated word.
    extended_lemma = lemma + tail.group(0) if lemma.casefold().endswith(words[-1].casefold()) else lemma
    return {**entity, "text": surface + tail.group(0), "lemma": extended_lemma, "end": tail.end()}


_CITY_WORD = re.compile(r"\b[^\W\d_]+\b")
_CITY_WORD_RUN = re.compile(r"\b[^\W\d_]+(?:[ \u00a0-][^\W\d_]+)+\b")
_MAX_CITY_SPAN_WORDS = 5


def _extend_multiword_city_spans(entities: list[dict], window: str) -> list[dict]:
    """Recover whole gazetteer fragments and emit each occurrence only once."""
    valid = {
        index: (entity["start"], entity["end"])
        for index, entity in enumerate(entities)
        if isinstance(entity.get("start"), int) and isinstance(entity.get("end"), int)
        and 0 <= entity["start"] < entity["end"] <= len(window)
    }
    places = {index: bounds for index, bounds in valid.items() if entities[index].get("label") in PLACE_TYPES}
    if not places:
        return entities
    # Tokenize once per window; locate each span without rescanning long runs.
    words = list(_CITY_WORD.finditer(window))
    starts = [word.start() for word in words]
    ends = [word.end() for word in words]
    candidates = {}
    checked = set()
    for source, (span_start, span_end) in places.items():
        first = bisect_right(starts, span_start) - 1
        last = bisect_left(ends, span_end)
        if first < 0 or last >= len(words) or ends[first] <= span_start or starts[last] >= span_end:
            continue
        # At most 14 multiword candidates for a one-word span, regardless of
        # transcript length. Longer spans leave less room for extension.
        for left in range(max(0, last - _MAX_CITY_SPAN_WORDS + 1), first + 1):
            for right in range(max(last, left + 1), min(len(words), left + _MAX_CITY_SPAN_WORDS)):
                start, end = starts[left], ends[right]
                if (start, end) in checked:
                    continue
                checked.add((start, end))
                surface = window[start:end]
                if _CITY_WORD_RUN.fullmatch(surface) and (canonical := canonical_city_name(surface)):
                    candidates[start, end] = (source, canonical)
    replacements = {}
    dropped = set()
    selected = []
    for (start, end), (source, canonical) in sorted(
        candidates.items(), key=lambda item: item[0][1] - item[0][0], reverse=True,
    ):
        if any(start < b and a < end for a, b in selected):
            continue
        selected.append((start, end))
        entity = entities[source]
        # A complete span already has the desired extent; preserve its metadata.
        replacements[source] = entity if valid[source] == (start, end) else {
            **entity, "text": window[start:end], "start": start, "end": end, "lemma": canonical,
        }
        dropped.update(index for index, (a, b) in valid.items() if start <= a < b <= end and index != source)
    return [replacements.get(index, entity) for index, entity in enumerate(entities) if index not in dropped]


# A transcript writes "białego Domu" and spaCy keeps only "Domu", which became an organization "dom".
_HOUSE_FORMS = frozenset({"dom", "domu", "domowi", "domem", "domy", "domów"})
_WHITE_BEFORE = re.compile(r"(?<![\w-])[Bb]ia(?:ły|łego|łemu|łym)[ \u00a0]+$")


def _resolve_bare_house(entities: list[dict], window: str) -> list[dict]:
    """"biały/białego ... Domu" -> one orgName "Biały Dom"; a "dom" without the adjective is no entity."""
    result = []
    for entity in entities:
        start, end = entity.get("start"), entity.get("end")
        if entity.get("label") == "persName" or (entity.get("text") or "").casefold() not in _HOUSE_FORMS:
            result.append(entity)
            continue
        if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(window):
            continue
        adjective = _WHITE_BEFORE.search(window, max(0, start - 12), start)
        # A capital "D" marks the name; "biały dom" is just a white house.
        if adjective is None or not window[start].isupper():
            continue
        result.append({
            **entity, "text": window[adjective.start():end], "label": "orgName", "lemma": "Biały Dom",
            "start": adjective.start(), "pos": "PROPN",
        })
    return result


# A named facility followed by its patron in the genitive is one organization (doc #11365,
# "Biblioteką Ronalda Reagana"): a closed list of capitalized head forms -> nominative.
_PATRON_HEADS = {
    form: forms.split()[0]
    for forms in (
        "Biblioteka Biblioteki Bibliotece Bibliotekę Biblioteką",
        "Uniwersytet Uniwersytetu Uniwersytetowi Uniwersytetem Uniwersytecie",
        "Lotnisko Lotniska Lotnisku Lotniskiem",
        "Muzeum",
        "Instytut Instytutu Instytutowi Instytutem Instytucie",
        "Fundacja Fundacji Fundację Fundacją",
    )
    for form in forms.split()
}
_PATRON_HEAD = re.compile(
    rf"(?<![\w-])({'|'.join(_PATRON_HEADS)})[ \u00a0]+(?:(?:im\.|imienia)[ \u00a0]+)?$"
)


def _join_patron_names(entities: list[dict], window: str) -> list[dict]:
    """Head word + adjacent genitive person -> one orgName; "w bibliotece Ronald Reagan" stays apart."""
    for person in list(entities):
        start, end = person.get("start"), person.get("end")
        if (
            person.get("label") != "persName" or "Case=Gen" not in (person.get("morph") or "")
            or not isinstance(start, int) or not isinstance(end, int) or not 0 < start < end <= len(window)
        ):
            continue
        head = _PATRON_HEAD.search(window, max(0, start - 40), start)
        if head is None:
            continue
        begin = head.start()
        inside = [
            other for other in entities
            if isinstance(other.get("start"), int) and isinstance(other.get("end"), int)
            and other["start"] < end and begin < other["end"]
        ]
        # A longer organization around the whole phrase already is the name.
        if any(other.get("label") != "persName" and (other["start"] < begin or other["end"] > end) for other in inside):
            continue
        entities = [other for other in entities if not any(other is item for item in inside)]
        entities.append({
            "text": window[begin:end], "label": "orgName",
            "lemma": _PATRON_HEADS[head[1]] + window[head.end(1):end],
            "start": begin, "end": end, "pos": "PROPN",
        })
    return entities


# The model often ends an organization at the abbreviation ("Sojuszu ds. Chin" -> "Sojuszu ds.", doc #11365).
_DS_END = re.compile(r"(?<![\w-])(?:ds\.|do[ \u00a0]+spraw)$")
# The object of "ds.": capitalized words ("Chin", "Praw Człowieka") or a genitive noun with its adjectives.
# Single separators only: repeated quantifiers over spaces would backtrack on a hostile text.
_DS_TAIL = re.compile(
    r"[ \u00a0](?:[A-ZĄĆĘŁŃÓŚŹŻ][\w-]*(?:[ \u00a0](?:i[ \u00a0])?[A-ZĄĆĘŁŃÓŚŹŻ][\w-]*)*"
    r"|[a-ząćęłńóśźż][\w-]*(?:[ \u00a0][a-ząćęłńóśźż]+(?:ego|ej|ych))*)"
)


def _complete_ds_names(entities: list[dict], window: str) -> list[dict]:
    """An orgName cut at "ds." takes the object that follows; entities inside that object are part of the name."""
    for entity in list(entities):
        start, end = entity.get("start"), entity.get("end")
        if (
            entity.get("label") != "orgName" or not isinstance(start, int) or not isinstance(end, int)
            or not 0 <= start < end <= len(window) or not _DS_END.search(window[start:end])
        ):
            continue
        tail = _DS_TAIL.match(window, end)
        if tail is None or not any(item is entity for item in entities):
            continue
        stop = tail.end()
        entities = [
            other for other in entities
            if other is not entity and not (
                isinstance(other.get("start"), int) and isinstance(other.get("end"), int)
                and start <= other["start"] and other["end"] <= stop
            )
        ]
        entities.append({**entity, "text": window[start:stop], "lemma": window[start:stop], "end": stop})
    return entities


def _hyphenated_person_parts(surface: str) -> tuple[str, ...]:
    parts = tuple(unidecode(surface).casefold().split("-"))
    return parts if len(parts) == 2 and all(part.isalpha() for part in parts) else ()


def _person_part_matches(first: str, second: str) -> bool:
    shorter, longer = sorted((first, second), key=len)
    return longer.startswith(shorter) and len(longer) - len(shorter) <= 3


def _join_hyphenated_person_spans(
    entities: list[dict], window: str, corroborating: set[tuple[str, ...]],
) -> list[dict]:
    """Join adjacent person spans only with independent raw-span evidence."""
    joined: list[dict] = []
    index = 0
    while index < len(entities):
        first = entities[index]
        if index + 1 < len(entities):
            second = entities[index + 1]
            start, end = first.get("start"), first.get("end")
            next_start, next_end = second.get("start"), second.get("end")
            if (
                first.get("label") == second.get("label") == "persName"
                and all(isinstance(offset, int) for offset in (start, end, next_start, next_end))
                and 0 <= start < end < next_start < next_end <= len(window)
                and window[end:next_start] == "-"
            ):
                parts = _hyphenated_person_parts(window[start:next_end])
                if parts and any(
                    all(_person_part_matches(part, evidence) for part, evidence in zip(parts, candidate))
                    for candidate in corroborating
                ):
                    joined.append({
                        **first, "text": window[start:next_end],
                        "lemma": (first.get("lemma") or "") + "-" + (second.get("lemma") or ""),
                        "end": next_end,
                    })
                    index += 2
                    continue
        joined.append(first)
        index += 1
    return joined


# spaCy glues the name of a parliament chamber to the person who follows it ("Izby Gmin Nusrat Ghani").
# The list is closed, so the split needs no second mention of the surname.
_PARLIAMENT_CHAMBER_RE = re.compile(r"Izb(?:a|y|ie|ę|ą|o) (?:Gmin|Lordów|Reprezentantów) ")


def _followed_by_a_person(surface: str) -> bool:
    """A parliament chamber followed by exactly a first name and a surname."""
    chamber = _PARLIAMENT_CHAMBER_RE.match(surface)
    if chamber is None:
        return False
    tail = surface[chamber.end():]
    name = tail.split()
    return (
        len(name) == 2 and all(word[0].isupper() and not word.isupper() for word in name)
        and not canonical_country_name(tail)  # "Izby Reprezentantów Stanów Zjednoczonych"
    )


def _split_org_person_tail(entities: list[dict], window: str, standalone: list[dict]) -> list[dict]:
    """Split an organization followed by a person whose surname occurs on its own."""
    surnames = {
        unidecode(value).casefold()
        for mention in standalone
        for value in (mention.get("text"), mention.get("lemma"))
        if value
    }
    surnames.discard("")

    def matches_surname(form: str, surname: str) -> bool:
        shorter, longer = sorted((form, surname), key=len)
        return bool(shorter) and _person_part_matches(shorter, longer) and (
            shorter == longer or longer[len(shorter):].isalpha()
        )

    result = []
    for entity in entities:
        if entity.get("label") != "orgName":
            result.append(entity)
            continue
        surface = entity.get("text") or ""
        words = list(re.finditer(r"\S+", surface))
        start, end = entity.get("start"), entity.get("end")
        if (
            len(words) < 4
            or not all(word.group()[0].isupper() for word in words[:-1])
            or words[-1].group().isupper()
            or not isinstance(start, int) or not isinstance(end, int)
            or not 0 <= start < end <= len(window) or window[start:end] != surface
        ):
            result.append(entity)
            continue

        lemmas = (entity.get("lemma") or "").split()
        aligned_lemmas = len(lemmas) == len(words)
        last_forms = {unidecode(words[-1].group()).casefold()}
        if aligned_lemmas:
            last_forms.add(unidecode(lemmas[-1]).casefold())
        if not _followed_by_a_person(surface) and not any(
            matches_surname(form, surname) for form in last_forms for surname in surnames
        ):
            result.append(entity)
            continue

        # The service reports the original span's root metadata without its position.
        metadata = {key: value for key, value in entity.items() if key not in {"pos", "morph", "tokens"}}
        head_end, tail_start = words[-3].end(), words[-2].start()
        head, tail = surface[:head_end], surface[tail_start:]
        result.extend((
            {**metadata, "text": head, "end": start + head_end,
             "lemma": " ".join(lemmas[:-2]) if aligned_lemmas else head},
            {**metadata, "text": tail, "start": start + tail_start, "label": "persName",
             "lemma": " ".join(lemmas[-2:]) if aligned_lemmas else tail},
        ))
    return result


# Folded forms collapse "agencją" into "agencja" and "agencję" into "agencje".
_MEDIA_INDICATORS = {
    "agencja", "agencji", "agencje", "portal", "portalu", "serwis", "serwisu",
    "dziennik", "dziennika", "gazeta", "gazety", "telewizja", "telewizji",
    "stacja", "stacji", "tygodnik", "tygodnika",
}


def _split_glued_person_spans(
    entities: list[dict], window: str, standalone: list[dict],
    surnames: set[str], nominative_mentions: set[tuple[str, str]],
) -> list[dict]:
    """Split glued person spans with corroboration or trim an attached collective subject."""
    result = []
    for entity in entities:
        surface = entity.get("text") or ""
        words = list(re.finditer(r"\S+", surface))
        tokens = entity.get("tokens")
        start, end = entity.get("start"), entity.get("end")
        if (
            entity.get("label") != "persName" or len(words) not in {2, 3}
            or not isinstance(start, int) or not isinstance(end, int)
            or not 0 <= start < end <= len(window) or window[start:end] != surface
        ):
            result.append(entity)
            continue
        span_lemmas = (entity.get("lemma") or "").split()
        if len(words) == 2 and words[0].group()[0].isupper() and start and window[start - 1].isspace():
            preceding = window[:start].rsplit(maxsplit=1)
            if preceding and unidecode(preceding[-1]).casefold() in _MEDIA_INDICATORS:
                # The media indicator must immediately precede the span, even
                # when the indicator itself is preceded by modifiers.
                media_name, person_name = (word.group() for word in words)
                folded_person = unidecode(person_name).casefold()
                person_forms = {folded_person}
                if len(span_lemmas) == 2:
                    person_forms.add(unidecode(span_lemmas[1]).casefold())
                candidates = {
                    evidence.get("lemma") or evidence["text"]
                    for evidence in standalone
                    if any(unidecode(form).casefold() in person_forms
                           for form in (evidence["text"], evidence.get("lemma") or evidence["text"]))
                }
                folded_media = unidecode(media_name).casefold()
                for evidence in entities:
                    if evidence is entity or evidence.get("label") != "persName":
                        continue
                    evidence_words = (evidence.get("text") or "").split()
                    if (
                        len(evidence_words) < 2
                        or unidecode(evidence_words[-1]).casefold() != folded_person
                        or unidecode(evidence_words[0]).casefold() == folded_media
                    ):
                        continue
                    evidence_lemmas = (evidence.get("lemma") or "").split()
                    if len(evidence_lemmas) == len(evidence_words):
                        candidates.add(evidence_lemmas[-1])
                    else:
                        candidates.add(evidence_words[-1])
                if len(candidates) == 1:
                    # A hyphenated word may cover several spaCy tokens.
                    media_tokens, person_tokens = [], []
                    if isinstance(tokens, list) and all(
                        isinstance(token, dict) and isinstance(token.get("text"), str) and token["text"]
                        for token in tokens
                    ):
                        token_offset = 0
                        for token in tokens:
                            group = media_tokens if token_offset < len(media_name) else person_tokens
                            group.append(token)
                            token_offset += len(token["text"])
                        if (
                            "".join(token["text"] for token in media_tokens) != media_name
                            or "".join(token["text"] for token in person_tokens) != person_name
                        ):
                            media_tokens, person_tokens = [], []
                    for word, group, label, lemma, morph_index in zip(
                        words, (media_tokens, person_tokens), ("orgName", "persName"),
                        (media_name, candidates.pop()), (0, -1),
                    ):
                        morph = group[morph_index].get("morph") if group else ""
                        result.append({**entity, "text": word.group(), "label": label, "lemma": lemma,
                                       "start": start + word.start(), "end": start + word.end(),
                                       "morph": morph if isinstance(morph, str) else "", "tokens": group})
                    continue
        if (
            not isinstance(tokens, list) or len(tokens) != len(words)
            or not all(isinstance(token, dict) for token in tokens)
            or [token.get("text") for token in tokens] != [word.group() for word in words]
        ):
            result.append(entity)
            continue
        features = [dict(part.split("=", 1) for part in (token.get("morph") or "").split("|")
                         if "=" in part) for token in tokens]
        oblique_cases = {"Gen", "Dat", "Acc", "Ins", "Loc", "Voc"}
        if len(words) == 3:
            given, surname, subject = features
            if (
                is_collective_subject(words[2].group())
                and given.get("Case") in oblique_cases and given["Case"] == surname.get("Case")
                and given.get("Number") == surname.get("Number") == "Sing"
                and given.get("Gender") and given["Gender"] == surname.get("Gender")
                and subject.get("Case") == "Nom" and subject.get("Number") == "Plur"
                and len(span_lemmas) == 3 and all(word[0].isupper() for word in span_lemmas[:2])
            ):
                name_end = words[1].end()
                result.append({**entity, "text": surface[:name_end], "lemma": " ".join(span_lemmas[:2]),
                               "end": start + name_end, "morph": tokens[1].get("morph"), "tokens": tokens[:2]})
            else:
                result.append(entity)
            continue
        first, second = features
        first_surface = words[0].group().casefold()
        first_lemma = span_lemmas[0].casefold() if span_lemmas else ""
        # spaCy can give the subject the preceding surname's case. Require the
        # first name to be attested as a surname and the unchanged second form
        # to be nominative on its own before overriding that agreement.
        recovered_subject = (
            second.get("Case") != "Nom"
            and first.get("Case") == second.get("Case")
            and first.get("Number") == second.get("Number") == "Sing"
            and len(span_lemmas) == 2
            and first_surface != first_lemma
            and _person_part_matches(first_surface, first_lemma)
            and first_lemma in surnames
            and any((evidence.get("lemma") or evidence["text"]).casefold() == first_lemma
                    for evidence in standalone)
            and words[1].group().casefold() == span_lemmas[1].casefold()
            and (span_lemmas[1].casefold(), second.get("Gender", "")) in nominative_mentions
        )
        if (
            features[0].get("Case") not in oblique_cases
            or (second.get("Case") != "Nom" and not recovered_subject)
            or not features[0].get("Gender")
            or features[0]["Gender"] != features[1].get("Gender")
        ):
            result.append(entity)
            continue
        lemmas = span_lemmas if recovered_subject else []
        if not recovered_subject:
            for index, word in enumerate(words):
                forms = [unidecode(word.group()).casefold()]
                if len(span_lemmas) == 2:
                    forms.append(unidecode(span_lemmas[index]).casefold())
                candidates = {
                    evidence.get("lemma") or evidence["text"]
                    for evidence in standalone
                    if any(_person_part_matches(form, unidecode(other).casefold())
                           for form in forms
                           for other in (evidence["text"], evidence.get("lemma") or evidence["text"]))
                }
                # Conflicting evidence cannot supply a reliable lemma for grouping.
                if len(candidates) != 1:
                    break
                lemmas.append(candidates.pop())
        if len(lemmas) != 2:
            result.append(entity)
            continue
        for word, token, lemma in zip(words, tokens, lemmas):
            result.append({**entity, "text": word.group(), "lemma": lemma,
                           "start": start + word.start(), "end": start + word.end(),
                           "morph": token.get("morph") or "", "tokens": [token]})
    return result


def _service_url() -> str:
    from library.config_loader import load_config
    return (load_config().get("NER_SERVICE_URL") or DEFAULT_NER_SERVICE_URL).rstrip("/")


def _iter_windows(text: str, size: int = MAX_TEXT_CHARS, total_cap: int = MAX_TEXT_TOTAL):
    """Yield consecutive windows of at most `size` chars, cut at whitespace.

    The cut backs up to the nearest whitespace within WINDOW_BOUNDARY_BACKTRACK
    chars so a name straddling the boundary isn't split. Text beyond
    `total_cap` is dropped.
    """
    text = text[:total_cap]
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            floor = max(start, end - WINDOW_BOUNDARY_BACKTRACK)
            ws = max(text.rfind(" ", floor, end), text.rfind("\n", floor, end))
            if ws > start:
                end = ws
        yield text[start:end]
        start = end


class NERExtractionError(RuntimeError):
    """A complete NER extraction could not be obtained."""


class NERServiceUnavailable(RuntimeError):
    """The NER service could not be reached at all (confirmed via /healthz).

    Raised by entity_service.refresh_document_entities so callers can tell
    "service down" apart from "ran fine, found nothing" — extract_entities()
    itself still returns [] either way, preserving its existing contract.
    """


def is_available() -> bool:
    """Cheap /healthz probe — used to confirm a real outage vs. a genuinely empty extraction.

    Short timeout: this must not itself become a slow path in the common case
    (service up). Any exception counts as unavailable.
    """
    try:
        resp = requests.get(f"{_service_url()}/healthz", timeout=5)
        return resp.ok
    except requests.RequestException:
        return False


# spaCy splits "O’Brien" on a typographic apostrophe into "O", "’" and "Brien", so the surname is lost;
# with a straight one it stays a single token. Only an apostrophe between letters is replaced.
_INNER_APOSTROPHE_RE = re.compile(r"(?<=[^\W\d_])[\u2019\u02bc](?=[^\W\d_])")


def _restore_apostrophes(entity: dict, sent: str, original: str) -> dict:
    """Give the surface form back as the document writes it (the lemma keeps the straight apostrophe).

    ``sent`` is ``original`` with single characters swapped, so positions match in both.
    """
    surface = entity.get("text") or ""
    at = sent.find(surface) if "'" in surface else -1
    return entity if at < 0 else {**entity, "text": original[at:at + len(surface)]}


def _extract_entities(text: str, *, strict: bool) -> list[dict]:
    """Return raw entities from the NER service: [{text, label, lemma, start, end}, ...].

    Long texts are processed in windows (see _iter_windows) and the mentions
    concatenated — note start/end offsets are window-relative, not absolute;
    the aggregation path ignores them. Empty list on total failure (service
    down, timeout, bad response) — callers must treat "no entities" and
    "service unavailable" the same way. When a later window fails, the
    mentions collected so far are returned (partial coverage beats none) and
    remaining windows are skipped to avoid hammering a failing service.
    """
    if not text or not text.strip():
        return []
    text = strip_markdown_emphasis(text)
    text = strip_content_markers(text)
    original_windows: list[str] = []
    raw_windows: list[tuple[str, list[dict]]] = []
    for window_index, original in enumerate(_iter_windows(text), start=1):
        window = _INNER_APOSTROPHE_RE.sub("'", original)
        try:
            resp = requests.post(
                f"{_service_url()}/ner",
                json={"text": window},
                timeout=REQUEST_TIMEOUT_S,
            )
            resp.raise_for_status()
            entities = resp.json().get("entities", [])
            if not isinstance(entities, list):
                raise ValueError("NER service returned unexpected payload shape")
            raw_windows.append((window, entities))
            original_windows.append(original)
        except (requests.RequestException, ValueError) as exc:
            message = f"NER extraction failed in window {window_index}: {exc}"
            if strict:
                raise NERExtractionError(message) from exc
            logger.warning(message)
            break
    corroborating = {
        parts
        for _, entities in raw_windows
        for entity in entities
        if entity.get("label") == "persName"
        if (parts := _hyphenated_person_parts(entity.get("text") or ""))
    }
    standalone = [
        entity for _, entities in raw_windows for entity in entities
        if entity.get("label") == "persName" and len((entity.get("text") or "").split()) == 1
        and len((entity.get("lemma") or entity["text"]).split()) == 1
    ]
    surnames = {
        parts[-1].casefold()
        for _, entities in raw_windows for entity in entities
        if entity.get("label") == "persName"
        and len((parts := (entity.get("lemma") or "").split())) == 2
    }
    nominative_mentions = {
        (entity["text"].casefold(), gender.removeprefix("Gender="))
        for entity in standalone
        if "Case=Nom" in (morph := (entity.get("morph") or "").split("|"))
        for gender in morph if gender.startswith("Gender=")
    }
    result = []
    for (window, entities), original in zip(raw_windows, original_windows):
        entities = _split_org_person_tail(entities, window, standalone)
        spans = _extend_multiword_city_spans(
            _split_glued_person_spans(
                _join_hyphenated_person_spans(entities, window, corroborating), window, standalone,
                surnames, nominative_mentions,
            ), window,
        )
        spans = _join_patron_names(_resolve_bare_house(spans, window), window)
        spans = _complete_ds_names(spans, window)
        window_entities = _apply_historical_states(annotate_ethnic_groups([
            _extend_country_span(_extend_hyphenated_span(entity, window), window)
            for entity in restore_ice_mentions(restore_sisi_mentions(spans, window), window)
        ], window), window)
        result.extend(_restore_apostrophes(entity, window, original) for entity in window_entities)
    return result


def _apply_historical_states(entities: list[dict], window: str) -> list[dict]:
    """Former states, taken from the text itself, each as ONE place.

    spaCy misses them ("Abisynię"), calls them organizations ("III Rzesza") or cuts them apart
    ("Austro-Węgry" -> "Austro" + a present-day "Węgry"). A longer place around the name
    ("Prusach Wschodnich") is another place and wins; a longer organization is kept next to the state.
    """
    for name, start, end in find_historical_states(window):
        kept, covered = [], False
        for entity in entities:
            begin, stop = entity.get("start"), entity.get("end")
            if begin is None or stop is None or begin >= end or start >= stop:
                kept.append(entity)
            elif begin <= start and stop >= end and (begin, stop) != (start, end):
                kept.append(entity)
                covered = covered or entity.get("label") in PLACE_TYPES
        if not covered:
            kept.append({"text": window[start:end], "label": "placeName", "lemma": name, "start": start, "end": end})
        entities = kept
    return entities


def extract_entities(text: str) -> list[dict]:
    """Best-effort extraction; preserves partial-result legacy behavior."""
    return _extract_entities(text, strict=False)


def extract_entities_strict(text: str) -> list[dict]:
    """Return only a complete extraction; raise on failure of any text window."""
    return _extract_entities(text, strict=True)


def warmup_async() -> None:
    """Fire-and-forget /ner probe in a daemon thread to pre-load the spaCy model.

    Call at the start of scripts that will use NER later (youtube analysis):
    the one-time model load (~90s on the NAS after a container restart) then
    overlaps with S3 downloads / LLM calls instead of stalling the first real
    extraction. Errors are ignored — warmup must be invisible when the
    service is down.
    """
    import threading

    def _probe() -> None:
        try:
            requests.post(f"{_service_url()}/ner", json={"text": "ping"}, timeout=REQUEST_TIMEOUT_S)
        except Exception:
            logger.debug("NER warmup probe failed (ignored)")

    threading.Thread(target=_probe, name="ner-warmup", daemon=True).start()


_ADJECTIVAL_SURNAME_RE = re.compile(
    r"[^\W\d_]+(?:ow|ew|sk|ck|dzk)(?:a|ą|ej|iej|i|y|iego|iemu|im|ym)", re.IGNORECASE,
)


def _is_adjectival_surname(surface: str) -> bool:
    """One capitalized word shaped like a Slavic surname that declines like an adjective.

    spaCy tags these POS=ADJ (Zacharowa, Pawłowa, Kowalskiej, Nowackiego), so the
    POS filter in aggregate_entities_detailed() would drop every mention of such a
    person. Only the shape is checked; a common adjective that spaCy mislabels as
    persName is caught later by person_context_classifier's single-word review.
    """
    return len(surface.split()) == 1 and _ADJECTIVAL_SURNAME_RE.fullmatch(surface) is not None


def _is_initials_only(surface: str) -> bool:
    tokens = surface.split()
    return bool(tokens) and all(
        re.fullmatch(r"[^\W\d_]\.", token, re.UNICODE) and token[0].isupper()
        for token in tokens
    )


def _strip_person_final_period(value: str) -> str:
    """Remove sentence punctuation, preserving initials and name suffixes."""
    token = value.split()[-1] if value else ""
    stem = token[:-1]
    if (
        token.endswith(".") and "." not in stem
        and sum(char.isalpha() for char in stem) >= 3
        and stem.casefold() not in {"jr", "sr", "jun", "sen"}
    ):
        return value[:-1]
    return value


def _preferred_spelling(spellings: Counter[str], order: list[str]) -> str:
    """Pick the most frequent capitalized spelling, with first-seen tie breaks."""
    capitalized = [value for value in order if value and value[0].isupper()]
    candidates = capitalized or order
    return max(candidates, key=lambda value: (spellings[value], -order.index(value)))


def _deduplicated_spellings(spellings: Counter[str], order: list[str]) -> list[str]:
    """Collapse case-only variants while preserving first-seen key order."""
    buckets: dict[str, Counter[str]] = {}
    bucket_order: list[str] = []
    spelling_order: dict[str, list[str]] = {}
    for value in order:
        key = value.casefold()
        if key not in buckets:
            buckets[key] = Counter()
            spelling_order[key] = []
            bucket_order.append(key)
        if value not in spelling_order[key]:
            spelling_order[key].append(value)
        buckets[key][value] += spellings[value]
    return [_preferred_spelling(buckets[key], spelling_order[key]) for key in bucket_order]


def _is_masculine_locative(surface: str, lemma: str, morph: str) -> bool:
    """"Londynie" -> "Londyn" is a whole lemma, not a cut one (doc #11365).

    A vowel before the final consonant keeps the neuter cuts out ("Wilnie" -> "Wiln", "Brnie" -> "Brn").
    """
    return (
        "Case=Loc" in morph and "Gender=Masc" in morph and len(lemma) >= 5
        and surface.casefold() == lemma.casefold() + "ie" and lemma[-2].casefold() in "aeiouyóąę"
    )


def _is_truncated_lemma(base: str, variants: list[str]) -> bool:
    """Detect spaCy lemmas such as Brn/Wiln/Wegr cut from every full surface."""
    base_key = base.casefold()
    return bool(variants) and all(
        variant.casefold().startswith(base_key)
        and variant.casefold() != base_key
        and len(variant) - len(base) >= 2
        for variant in variants
    )


# geogName/placeName are one grouping "family" after label merging; orgName
# joins it only when canonical_country_for_surface() confirms the surface is
# a country (see COUNTRY_CHECK_TYPES). A confirmed country mislabeled orgName
# by spaCy must be stored as a place, never as a fake Organization.
PLACE_TYPES = {"geogName", "placeName"}

# Labels where a mangled multiword lemma (spaCy's Span.lemma_ concatenates
# per-token lemmas and loses Polish adjective agreement, e.g. "Morze
# Czerwone" -> lemma "Morze czerwony") can be repaired by preferring an
# in-text nominative surface form over the lemma. Extended to orgName
# (multiword organization names suffer the identical lemmatizer bug, e.g.
# "Siły Zbrojne Sudanu" -> lemma "siła Zbrojny Sudan").
NOMINATIVE_PREFERENCE_TYPES = {"geogName", "placeName", "orgName"}

# Labels checked against the country gazetteer. Includes orgName because
# spaCy sometimes tags a country name as an organization (participle-heavy
# names like "Zjednoczone Emiraty Arabskie" get parsed as if headed by a
# verb); a confirmed country match always overrides the NER label.
COUNTRY_CHECK_TYPES = {"geogName", "placeName", "orgName"}


def _split_rename_org_spans(entities: list[dict]) -> tuple[list[dict], set[str]]:
    """Split closed-form organization renames and return their exact surfaces."""
    mentions: list[dict] = []
    split_surfaces: set[str] = set()
    for ent in entities:
        surface = normalize_ner_text(strip_wrapping_quotes(ent.get("text") or ""))
        if ent.get("label") != "orgName" or surface.count(" na ") != 1:
            mentions.append(ent)
            continue
        parts = [part.strip() for part in surface.split(" na ")]
        if not all(part and part[0].isupper() for part in parts):
            mentions.append(ent)
            continue
        first, second = (unidecode(part.split()[0]).casefold() for part in parts)
        shorter, longer = sorted((first, second), key=len)
        # The entire shorter first word must be a prefix of the longer one,
        # with at least six characters: Departamentu/Departament qualifies.
        if len(shorter) < 6 or not longer.startswith(shorter):
            mentions.append(ent)
            continue
        for part in parts:
            mention = {"text": part, "lemma": part, "label": "orgName"}
            if "pos" in ent:
                mention["pos"] = ent["pos"]
            # Neither root morphology nor original offsets describe a part.
            mentions.append(mention)
            split_surfaces.add(part)
    return mentions, split_surfaces


def aggregate_entities_detailed(
    entities: list[dict], types: tuple[str, ...] = ENTITY_TYPES,
) -> dict[tuple[str, str], dict]:
    """Normalize and group raw mentions into stable person/place/org entities.

    Quotation marks glued onto a span's edges by spaCy (source text quoting
    the phrase) are stripped before grouping (strip_wrapping_quotes).
    New ner_service payloads are filtered by root-token POS; payloads without
    POS retain legacy behavior. Country names, selected demonyms and exact
    uppercase abbreviations are canonicalized — including when spaCy mislabels
    a country as orgName (COUNTRY_CHECK_TYPES). Case-only duplicates share one
    display spelling, and geogName/placeName duplicates (plus orgName groups
    confirmed to be a country) share the more frequent label. Confirmed
    countries always resolve to geogName/placeName, defaulting to placeName
    when every mention was mislabeled orgName.
    Suspicious cut-off lemmas fall back to their best full surface form; for
    multiword geogName/placeName/orgName groups an in-text nominative surface
    (or, failing that, the best real surface form) is preferred over the
    lemma outright (NOMINATIVE_PREFERENCE_TYPES) — a mangled lemma is never a
    good display name even when it isn't "truncated" in the cut-off sense.
    Known single/hyphenated-word foreign cities (city_gazetteer.py) get the
    same deterministic treatment as geo features — the nominative-preference
    heuristic never applies to them since it requires a multiword surface.

    Shape: {(entity_type, base): {"count", "variants", "raw_lemmas"}}.
    raw_lemmas and optional country_mentions provenance are internal metadata
    for ner_exclusions; neither is persisted or returned by the API.
    """
    entities, split_org_surfaces = _split_rename_org_spans(entities)
    standalone_person_keys: set[str] = set()
    for ent in entities:
        if ent.get("label") != "persName":
            continue
        surface = normalize_ner_text(strip_wrapping_quotes(ent.get("text") or ""))
        if len(surface.split()) != 1 or surface[0].islower():
            continue
        lemma = normalize_ner_text(strip_wrapping_quotes(ent.get("lemma") or surface))
        surface = _strip_person_final_period(surface)
        lemma = _strip_person_final_period(lemma)
        standalone_person_keys.add(surface.casefold())
        if lemma:
            standalone_person_keys.add(lemma.casefold())

    rules = load_ner_normalization_rules()
    demonyms = {normalize_ner_text(value).casefold() for value in rules.get("demonyms", {})}
    preliminary: dict[tuple[str, str], dict] = {}
    for ent in entities:
        label = ent.get("label")
        if label not in types:
            continue
        surface = normalize_ner_text(strip_wrapping_quotes(ent.get("text") or ""))
        if not surface or _is_initials_only(surface):
            continue
        if surface[0].islower():
            continue
        lemma = normalize_ner_text(strip_wrapping_quotes(ent.get("lemma") or surface))
        if label == "persName":
            surface = _strip_person_final_period(surface)
            lemma = _strip_person_final_period(lemma)
        if not lemma:
            continue

        pos = normalize_ner_text(ent.get("pos") or "").upper() or None
        multiword_person = label == "persName" and len(surface.split()) >= 2
        # Doc #11137: the root of a country span such as "Sri Lanki" can be "Sri" (POS=X);
        # only that POS is forgiven, and only for a closed-gazetteer country.
        known_country_root_x = (
            pos == "X" and label in COUNTRY_CHECK_TYPES and canonical_country_for_surface(surface) is not None
        )
        # Doc #11299: foreign media names can have the article "The" as an X root.
        words = surface.split()
        foreign_org_root_x = (
            pos == "X" and label == "orgName" and len(words) >= 2
            and words[0] == "The" and all(word[0].isupper() for word in words[1:])
        )
        if pos is not None and pos not in {"NOUN", "PROPN"} and not known_country_root_x and not foreign_org_root_x:
            adjectival_surname = label == "persName" and _is_adjectival_surname(surface)
            if not multiword_person and not adjectival_surname:
                continue
            # spaCy's root token can be a Polish homograph instead of the
            # foreign surname: "Kim Jong Sik" -> lemma "kto Jong Sik",
            # POS=ADJ. The complete multiword surface is safer than that
            # corrupted lemma and still goes through person resolution.
            # A lone adjectival surname ("Zacharowa", "Kowalskiej") is tagged
            # ADJ the same way; its lemma is kept only when spaCy capitalized
            # it ("Zacharowa"), otherwise ("kowalski") the surface is used.
            if multiword_person or not lemma[0].isupper():
                lemma = surface
        if is_rejected_surface_lemma_pair(surface, lemma, pos):
            continue
        if multiword_person:
            stripped_country = strip_leading_oblique_country(surface)
            if stripped_country is not None:
                remainder, _country, taken = stripped_country
                lemma_words = lemma.split()
                same_word_count = len(lemma_words) == len(surface.split())
                lemma_remainder = " ".join(lemma_words[taken:]) if same_word_count else remainder
                if (
                    remainder.casefold() in standalone_person_keys
                    or (same_word_count and lemma_remainder.casefold() in standalone_person_keys)
                ):
                    lemma = lemma_remainder
        # spaCy sometimes tags a gazetteer place as an organization ("do Tela Avivwu")
        # or person ("Karolina Północna"); a closed-list name still denotes a place.
        if label in {"orgName", "persName"} and canonical_city_name(surface) is not None:
            label = "placeName"
        macro_region = (
            canonical_geopolitical_region_name(surface)
            if label in {*PLACE_TYPES, "orgName", "persName"} else None
        )
        # The complete bare name Donbas refers to the region; longer organization
        # names never match the closed inventory of place forms.
        if macro_region == "Donbas" or (label == "persName" and macro_region is not None):
            label = "placeName"
        if label in PLACE_TYPES and is_non_place_demonym(surface):
            continue

        country = canonical_country_for_surface(surface) if label in COUNTRY_CHECK_TYPES else None
        # Known seas/straits/gulfs/canals suffer the identical multiword-lemma
        # mangling as countries (see NOMINATIVE_PREFERENCE_TYPES above) but are
        # never a country, so this is checked independently and never joins the
        # is_country/family-merge path below.
        geo_feature = canonical_geo_feature_name(surface) if country is None and label in PLACE_TYPES else None
        # Known single/hyphenated-word foreign city names (city_gazetteer.py)
        # suffer a related bug: spaCy's lemma only reaches nominative for
        # cities it knows, so a rare name mentioned only in an inflected case
        # (e.g. "Omdurmanie") keeps the inflected form as both surface and
        # lemma, and NOMINATIVE_PREFERENCE_TYPES never engages (single-word
        # surfaces are excluded there). Checked after geo_feature since the
        # two lists are disjoint (cities vs. seas/straits/gulfs).
        city = canonical_city_name(surface) if country is None and geo_feature is None and label in PLACE_TYPES else None
        # Known foreign administrative regions/states (region_gazetteer.py)
        # suffer the same mangling as geo features (adjective-noun gender
        # agreement, e.g. "Kordofanu Północnego" never reduces to "Kordofan
        # Północny") — checked last since it's disjoint from both other lists.
        region = (
            canonical_region_name(surface)
            if country is None and geo_feature is None and city is None and label in PLACE_TYPES
            else None
        )
        # Known geopolitical/cultural macro-regions (geopolitical_region_gazetteer.py,
        # e.g. "Sahel", "Bliski Wschód") suffer the same mangling as the other
        # gazetteer lists and additionally have no reliable LocationIQ geocode
        # at all (place_verification.py synthesizes coordinates for them
        # instead of geocoding) — checked last since it's disjoint from the
        # other four lists.
        geo_region = (
            macro_region
            if country is None and geo_feature is None and city is None and region is None and label in PLACE_TYPES
            else None
        )
        # Historical states (historical_state_gazetteer.py, e.g. "Jugosławia",
        # "ZSRR") no longer exist, so no geocoder knows them; place_verification
        # synthesizes a resolved "historical" row for them. Checked last, disjoint.
        historical = (
            canonical_historical_state_name(surface)
            if country is None and geo_feature is None and city is None and region is None
            and geo_region is None and label in PLACE_TYPES
            else None
        )
        base = country or geo_feature or city or region or geo_region or historical or lemma
        # Only exact surfaces recovered from a rename in this batch override
        # standalone lemmas, so both mentions share an identity regardless of order.
        if label == "orgName" and surface in split_org_surfaces:
            base = surface
        key = (label, base.casefold())
        group = preliminary.setdefault(
            key,
            {
                "count": 0,
                "country_mentions": Counter(),
                "base_spellings": Counter(),
                "base_order": [],
                "surface_spellings": Counter(),
                "surface_order": [],
                "raw_lemma_spellings": Counter(),
                "raw_lemma_order": [],
                "nominative_surface_spellings": Counter(),
                "nominative_surface_order": [],
                "is_nominative_candidate": False,
                "has_case_evidence": False,
                "is_country": False,
                "is_gazetteer_match": False,
            },
        )
        group["count"] += 1
        if label in PLACE_TYPES and _is_masculine_locative(surface, lemma, ent.get("morph") or ""):
            group.setdefault("whole_lemma_surfaces", set()).add(surface.casefold())
        if label == "persName" and "Gender=Fem" in (ent.get("morph") or ""):
            group["has_feminine_mention"] = True
        is_demonym = False
        if country is not None:
            # Follow the same closed rules and abbreviation precedence as canonicalization.
            is_abbreviation = surface == surface.upper() and surface in rules.get("country_abbreviations", {})
            is_demonym = not is_abbreviation and (
                surface.casefold() in demonyms or canonical_country_for_demonym_pattern(surface) is not None
            )
        group["country_mentions"][(surface, lemma, is_demonym)] += 1
        for value, counter_name, order_name in (
            (base, "base_spellings", "base_order"),
            (surface, "surface_spellings", "surface_order"),
            (lemma, "raw_lemma_spellings", "raw_lemma_order"),
        ):
            group[counter_name][value] += 1
            if value not in group[order_name]:
                group[order_name].append(value)

        # A confirmed country, known geo feature or known city always wins the
        # display name deterministically (base_spellings already converges on
        # the canonical name below) — never let the nominative-surface
        # heuristic second-guess it with a differently-cased in-text surface.
        if country is not None:
            group["is_country"] = True
        elif any(match is not None for match in (geo_feature, city, region, geo_region, historical)):
            # Single-word gazetteer matches (cities) are, by construction, a
            # prefix of every inflected surface variant ("Omdurman" is a
            # prefix of "Omdurmanie") — exactly the shape _is_truncated_lemma
            # looks for. is_gazetteer_match routes normalized_groups around
            # that check entirely so a confirmed dictionary match is never
            # second-guessed back into an inflected surface.
            group["is_gazetteer_match"] = True
        elif label in NOMINATIVE_PREFERENCE_TYPES and len(surface.split()) >= 2:
            group["is_nominative_candidate"] = True
            morph = ent.get("morph") or ""
            # Legacy/incomplete payloads carry no morph at all — that is NOT
            # evidence the lemma is safe to distrust. Only override the lemma
            # with a real surface form when we positively know (from morph)
            # that mentions are inflected; otherwise fall through to the
            # lemma-based path (tier 3) unchanged from before this feature.
            if "Case=" in morph:
                group["has_case_evidence"] = True
            if "Case=Nom" in morph:
                group["nominative_surface_spellings"][surface] += 1
                if surface not in group["nominative_surface_order"]:
                    group["nominative_surface_order"].append(surface)

    # Doc #11299: spaCy calls "Haftara" nominative; require actual bare and
    # masculine oblique surfaces in this batch before correcting that lemma.
    for (label, inflected), source in list(preliminary.items()):
        if label != "persName" or not inflected.endswith("a") or source.get("has_feminine_mention"):
            continue
        stem = inflected[:-1]
        if len(stem) < 4 or not stem.isalpha() or stem[-1] in "aąeęiouóy":
            continue
        target = preliminary.get(("persName", stem))
        if target is None or any(value.casefold() != inflected for value in source["surface_order"]):
            continue
        surfaces = {value.casefold() for value in target["surface_order"]}
        if (
            stem not in surfaces or not surfaces.intersection({stem + "owi", stem + "em"})
            or any(len(value.split()) != 1 for value in surfaces)
        ):
            continue
        target["count"] += source["count"]
        target["country_mentions"].update(source["country_mentions"])
        for counter_name, order_name in (
            ("surface_spellings", "surface_order"),
            ("raw_lemma_spellings", "raw_lemma_order"),
        ):
            target[counter_name].update(source[counter_name])
            for value in source[order_name]:
                if value not in target[order_name]:
                    target[order_name].append(value)
        del preliminary[(label, inflected)]

    normalized_groups: list[dict] = []
    for (label, _base_key), group in preliminary.items():
        variants = _deduplicated_spellings(group["surface_spellings"], group["surface_order"])
        if group["nominative_surface_spellings"]:
            # 1. An actual in-text nominative beats everything else.
            base = _preferred_spelling(group["nominative_surface_spellings"], group["nominative_surface_order"])
        elif group["is_gazetteer_match"]:
            # A confirmed geo-feature/city gazetteer match is deterministic —
            # skip the truncated-lemma fallback (tier 3) entirely, since for a
            # single-word city the canonical base is always a legitimate
            # prefix of its inflected surface and would otherwise look
            # exactly like a truncated lemma.
            base = _preferred_spelling(group["base_spellings"], group["base_order"])
        elif group["is_nominative_candidate"] and group["has_case_evidence"]:
            # 2. No nominative in text, but morph positively confirms every
            #    mention is inflected — use the best real surface form
            #    instead of trusting a lemma we know is non-nominative (and
            #    possibly mangled by per-token concatenation).
            base = _preferred_spelling(group["surface_spellings"], group["surface_order"])
        else:
            # 3. Legacy path: lemma-derived base, with the truncated-lemma
            #    fallback (single-word cut-off lemmas like "Brn" -> "Brnem").
            base = _preferred_spelling(group["base_spellings"], group["base_order"])
            whole = group.get("whole_lemma_surfaces", set())
            if _is_truncated_lemma(base, variants) and not all(value.casefold() in whole for value in variants):
                base = _preferred_spelling(group["surface_spellings"], group["surface_order"])
        normalized_groups.append({
            "label": label, "base": base, "identity_key": _base_key, "variants": variants, **group,
        })

    merged: dict[tuple[str, str], dict] = {}
    for source in normalized_groups:
        family = (
            "place"
            if source["label"] in PLACE_TYPES or source.get("is_country")
            else source["label"]
        )
        # Merge on the stable phase-1 identity (country-or-lemma casefold),
        # never on the already display-preferred "base" — Faza 1/5's
        # nominative-vs-inflected choice is resolved independently per label
        # group and can legitimately differ in spelling (e.g. geogName finds
        # a nominative surface, placeName only has genitive mentions), which
        # would otherwise put them under two different merge keys and defeat
        # the whole point of cross-label merging.
        key = (family, source["identity_key"])
        group = merged.setdefault(
            key,
            {
                "count": 0,
                "country_mentions": Counter(),
                "label_counts": Counter(),
                "label_order": [],
                "base_spellings": Counter(),
                "base_order": [],
                "surface_spellings": Counter(),
                "surface_order": [],
                "raw_lemma_spellings": Counter(),
                "raw_lemma_order": [],
                "nominative_surface_spellings": Counter(),
                "nominative_surface_order": [],
                "is_nominative_candidate": False,
                "has_case_evidence": False,
                "is_country": False,
            },
        )
        group["count"] += source["count"]
        group["country_mentions"].update(source["country_mentions"])
        group["label_counts"][source["label"]] += source["count"]
        if source["label"] not in group["label_order"]:
            group["label_order"].append(source["label"])
        group["base_spellings"][source["base"]] += source["count"]
        if source["base"] not in group["base_order"]:
            group["base_order"].append(source["base"])
        group["is_nominative_candidate"] = group["is_nominative_candidate"] or source["is_nominative_candidate"]
        group["has_case_evidence"] = group["has_case_evidence"] or source["has_case_evidence"]
        group["is_country"] = group["is_country"] or source["is_country"]
        for value, counter_name, order_name in (
            *[(value, "surface_spellings", "surface_order") for value in source["surface_order"]],
            *[(value, "raw_lemma_spellings", "raw_lemma_order") for value in source["raw_lemma_order"]],
            *[
                (value, "nominative_surface_spellings", "nominative_surface_order")
                for value in source["nominative_surface_order"]
            ],
        ):
            source_counter = source[counter_name]
            group[counter_name][value] += source_counter[value]
            if value not in group[order_name]:
                group[order_name].append(value)

    result: dict[tuple[str, str], dict] = {}
    for group in merged.values():
        if group["is_country"]:
            # A confirmed country must be a place even when spaCy tagged every
            # mention as orgName; preserve a real place label when one exists.
            label_candidates = [value for value in group["label_order"] if value in PLACE_TYPES]
            label = (
                max(
                    label_candidates,
                    key=lambda value: (group["label_counts"][value], -group["label_order"].index(value)),
                )
                if label_candidates
                else "placeName"
            )
        else:
            label_candidates = [value for value in group["label_order"] if value != "orgName"] or group["label_order"]
            label = max(
                label_candidates,
                key=lambda value: (group["label_counts"][value], -group["label_order"].index(value)),
            )
        # Faza 1/5 priority repeated here (not just at the pre-merge stage):
        # merging geogName+placeName (or a country reclassified from
        # orgName) can combine a nominative-only source with a
        # higher-mention inflected-only source — without redoing the
        # priority here, plain frequency voting on base_spellings could
        # pick the grammatically wrong, but more frequent, inflected form.
        if group["nominative_surface_spellings"]:
            base = _preferred_spelling(group["nominative_surface_spellings"], group["nominative_surface_order"])
        elif group["is_nominative_candidate"] and group["has_case_evidence"]:
            base = _preferred_spelling(group["surface_spellings"], group["surface_order"])
        else:
            base = _preferred_spelling(group["base_spellings"], group["base_order"])
        result[(label, base)] = {
            "count": group["count"],
            "variants": _deduplicated_spellings(group["surface_spellings"], group["surface_order"]),
            "raw_lemmas": _deduplicated_spellings(
                group["raw_lemma_spellings"], group["raw_lemma_order"],
            ),
        }
        if (
            label == "orgName" and group["is_nominative_candidate"] and group["has_case_evidence"]
            and not group["nominative_surface_spellings"]
        ):
            # Internal hint: a new registry row asks for the nominative (org_nominative.py).
            result[(label, base)]["inflected_only"] = True
        if any(is_demonym for _, _, is_demonym in group["country_mentions"]):
            # Internal provenance only; refresh can remove individual demonym mentions.
            result[(label, base)]["country_mentions"] = group["country_mentions"]
    return result


def aggregate_entities(entities: list[dict], types: tuple[str, ...] = ENTITY_TYPES) -> dict[tuple[str, str], int]:
    """Group raw mentions by (entity_type, base form) with occurrence counts.

    Counts-only view of aggregate_entities_detailed() — see there for the
    grouping and filtering rules.
    """
    return {key: group["count"] for key, group in aggregate_entities_detailed(entities, types).items()}
