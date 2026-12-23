"""Non-LLM (gazetteer-based) canonicalization of well-known single/hyphenated-
word foreign city names in NER output.

Same bug class as geo_feature_gazetteer.py, but for cities instead of seas/
straits/gulfs: spaCy's Polish lemmatizer only reliably reduces a proper noun
to its nominative form when the name is well-represented in its training
data (e.g. "Chartumie"/"Chartumu" -> "Chartum"). A rare foreign city name
that the model doesn't know keeps its inflected surface as the "lemma"
too, e.g. "Omdurmanie" (locative: "w Omdurmanie") never resolves to
"Omdurman". ner_client.py's nominative-surface-preference heuristic
(NOMINATIVE_PREFERENCE_TYPES) doesn't help here either — it only applies to
multiword mentions (len(surface.split()) >= 2), and a single-word city name
mentioned only once, only in an inflected case, has no in-text nominative to
prefer anyway. The mangled inflected string then also breaks geocoding — the
geocoder is asked to resolve "Omdurmanie", which is not a place name (see
the doc #9394 investigation this module fixes: "Omdurmanie" verified=false,
while "Port Sudanu"/"Port Sudanem" leaked the genitive/instrumental case into
entity_text the same way).

This is a small, closed list of cities that recur in the geopolitics-focused
reporting Lenie ingests (currently: Sudan civil war and Riyadh/Saudi airport
coverage) — not an
exhaustive gazetteer (compare country_gazetteer.py's ~190-country list).
Matching mirrors geo_feature_gazetteer.py: word-stem regex against a
diacritic-stripped, lowercased mention, requiring the ENTIRE surface to
match — safe to call unconditionally on every geogName/placeName mention
without a prior "is this a known city" filter.
"""

import logging
import re
import threading
from dataclasses import dataclass

from unidecode import unidecode

from library import ner_gazetteer_store

logger = logging.getLogger(__name__)

# name_pl, variants: same token-pattern convention as geo_feature_gazetteer.py
# — a token ending in "*" matches as a word stem (\bTOKEN\w*), tokens
# separated by whitespace match adjacent words (optionally hyphenated, so
# "al faszir*" also matches the "Al-Faszir"/"Al-Fasziru" hyphenated surface).
_CITY_DATA: list[tuple[str, tuple[str, ...]]] = [
    # doc #9394: spaCy keeps the accusative "Gazę" as its lemma, so the
    # single-word nominative-preference path never gets a chance to recover
    # the canonical city name.
    ("Gaza", ("gaza", "gaze", "gazy", "gazie", "gazo")),
    ("Omdurman", ("omdurman*",)),
    ("Al-Faszir", ("al faszir*",)),
    # Two accepted transliterations of the same city — kept as separate
    # variants since the DSL only supports one trailing "*" per token.
    ("Al-Ubajjid", ("al ubajjid*", "al ubajid*")),
    ("Port Sudan", ("port sudan*",)),
    # doc #10770: spaCy keeps the locative in "w Rijadzie" as its lemma.
    # doc #10872: the transcript spells the capital "Riad", and spaCy keeps
    # the locative "Riadzie" as its lemma: "Ambasada Indii w Riadzie potwierdziła
    # tożsamość pilota i w oświadczeniu poinformowała, że znajduje się on
    # w szpitalu w Tabuk". The geocoder received "Riadzie" and found nothing
    # (geocode_cache.resolved=false).
    ("Rijad", ("rijad*", "riad*")),
    # doc #10872: the transcript spells the US state "Luisiana", and spaCy
    # keeps the locative "Luisianie" as its lemma. The geocoder received
    # "Luisianie" and found nothing (geocode_cache 1279, resolved=false).
    ("Luizjana", ("luizjan*", "luisian*")),
    # doc #11237: spaCy tags these US states as persName with mangled adjective
    # lemmas, or keeps the locative form that sends the geocoder to a street.
    # doc #11238: the English spelling "Texas" was tagged orgName (a new, empty organization),
    # while the Polish "Teksas" is a placeName; both name the US state.
    ("Teksas", ("teksas*", "texas*")),
    ("Karolina Północna", ("karolin* polnocn*",)),
    ("Karolina Południowa", ("karolin* poludniow*",)),
    # doc #10872: the Polish name of the city; a capitalized "Królewiec" that spaCy
    # finds folds into Kaliningrad (the lowercase "królewca" is place_mention_gazetteer's job).
    ("Kaliningrad", ("krolewiec", "krolewc*", "kaliningrad", "kaliningradu", "kaliningradzie",
                     "kaliningradem", "kaliningradowi", "kaliningrada")),
    # doc #10872: "do Tela Avivwu" (transcript spelling + genitive) was tagged orgName by spaCy;
    # aggregate_entities_detailed() relabels an orgName that names a gazetteer city as a place.
    ("Tel Awiw", ("tel aviv*", "tela aviv*", "tel awiw*", "tela awiw*")),
    # doc #11365: "w Londynie" / "w Belgradzie" reached the geocoder inflected and were answered with a
    # monument carrying that form in its name. Closed forms: "londyńska" and "belgradzki" are not the city.
    ("Londyn", ("londyn", "londynu", "londynowi", "londynem", "londynie")),
    ("Belgrad", ("belgrad", "belgradu", "belgradowi", "belgradem", "belgradzie")),
]


@dataclass(frozen=True)
class CityPattern:
    regex: re.Pattern
    fixed_chars: int
    stem_tokens: int

    def fullmatch_with_suffix_limit(self, mention: str) -> bool:
        """Match a complete mention while allowing at most 4 chars per stem suffix."""
        if self.regex.fullmatch(mention) is None:
            return False
        mention_chars = len(re.sub(r"[\s-]+", "", mention))
        return mention_chars - self.fixed_chars <= 4 * self.stem_tokens


def _compile_variant(variant: str) -> CityPattern:
    parts = []
    fixed_chars = 0
    stem_tokens = 0
    for token in variant.split():
        if token.endswith("*"):
            fixed = token[:-1]
            parts.append(r"\b" + re.escape(fixed) + r"\w*")
            fixed_chars += len(fixed)
            stem_tokens += 1
        else:
            parts.append(r"\b" + re.escape(token) + r"\b")
            fixed_chars += len(token)
    return CityPattern(
        regex=re.compile(r"[\s-]+".join(parts)),
        fixed_chars=fixed_chars,
        stem_tokens=stem_tokens,
    )


compile_variant = _compile_variant

_compiled_state: tuple[int, tuple[tuple[str, tuple[CityPattern, ...]], ...]] | None = None
_compiled_lock = threading.Lock()


def _compiled_cities() -> tuple[tuple[str, tuple[CityPattern, ...]], ...]:
    """Seed list from code plus database entries (ADR-029), recompiled when the store refreshes.

    A database entry can only add patterns (to an existing name or as a new name) — it never
    removes or overrides a seed entry. An invalid database pattern is skipped with a warning.
    """
    global _compiled_state
    version = ner_gazetteer_store.cache_version()
    state = _compiled_state
    if state is not None and state[0] == version:
        return state[1]
    with _compiled_lock:
        merged: dict[str, list[str]] = {name_pl: list(variants) for name_pl, variants in _CITY_DATA}
        by_folded = {name_pl.casefold(): name_pl for name_pl in merged}
        for entry in ner_gazetteer_store.get_entries(ner_gazetteer_store.KIND_CITY):
            name_pl = by_folded.setdefault(entry.name_pl.casefold(), entry.name_pl)
            merged.setdefault(name_pl, []).extend(entry.patterns)
        compiled = []
        for name_pl, variants in merged.items():
            patterns = []
            for variant in variants:
                try:
                    patterns.append(_compile_variant(variant))
                except re.error:
                    logger.warning("Invalid city gazetteer pattern %r for %r skipped", variant, name_pl)
            compiled.append((name_pl, tuple(patterns)))
        _compiled_state = (version, tuple(compiled))
        return _compiled_state[1]


def canonical_city_name(mention: str) -> str | None:
    """Return the canonical Polish name when one mention matches in full.

    Like geo_feature_gazetteer.canonical_geo_feature_name(), every gazetteer
    pattern must consume the complete normalized mention — safe for NER
    surface normalization without treating an arbitrary fragment as the
    entity.
    """
    # A trailing hyphen is a tokenizer artifact ("Bab al-Mandab" is cut after "Bab al-"), never part of a name.
    normalized = unidecode(mention).strip(" \t-").lower()
    if not normalized:
        return None
    matches = {
        name_pl
        for name_pl, patterns in _compiled_cities()
        if any(pattern.fullmatch_with_suffix_limit(normalized) for pattern in patterns)
    }
    return next(iter(matches)) if len(matches) == 1 else None
