"""Persist NER entities (persons/places) per document — MVP of docs/ner-integration-plan.md.

Sits between the NER client (library/ner_client.py) and the document_entities
table: extract → aggregate by (type, base form) → replace the document's rows.
Entities are derived data, so a refresh replaces previous rows instead of
merging (unlike doc.tags, which accumulates across runs) — except rows with
source='manual' (set by merge_document_entities()), which survive a refresh.
"""

import datetime
import logging
import re
from collections import Counter
from functools import cache, partial

from sqlalchemy import delete, func, select, update
from unidecode import unidecode

from library.db.models import (
    Document,
    DocumentEntity,
    DocumentOrganization,
    NerChannelGlossaryEntry,
    NerContextClassification,
    NerExclusion,
    NerGlossaryApplication,
    NerTemporalCandidate,
)
from library.ai_abbreviation_forms import normalize_ai_forms
from library import org_nominative
from library.media_heads import add_media_head_variants
from library.org_descriptors import identity_variants
from library.content_period import historical_periods
from library.entity_text import document_ner_text
from library.ner_channel_glossary import GlossaryEntry, apply_glossary, restore_original_variants
from library.ner_client import NERServiceUnavailable, aggregate_entities_detailed, extract_entities, is_available
from library.ner_normalization import normalize_ner_text, strip_content_markers, strip_markdown_emphasis
from library.org_compound_names import merge_compound_org_names
from library.org_generic_nouns import is_generic_group
from library.organization_registry import (
    CONFIDENCE_CANONICAL_MATCHED,
    CONFIDENCE_CONTEXT_LLM_MATCHED,
    TASK as ORGANIZATION_ALIAS_TASK,
    ambiguous_alias_candidates_for_forms,
    merge_ner_groups,
    resolve_or_create,
    select_ambiguous_alias_candidate_with_llm,
)
from library.prompt_templates import load_active_prompt

logger = logging.getLogger(__name__)


def _organization_document_context(doc, periods: list[str] | None = None) -> str:
    """Short cues about the document (channel, publication date, country tags) for resolving
    an ambiguous organization name. Country tags are only a hint: they are missing on many
    documents (doc #11237 is entirely about the USA and has none), so an empty result is normal."""
    if doc is None:
        return ""
    parts = []
    byline = getattr(doc, "byline", None)
    if isinstance(byline, str) and byline:
        parts.append(f"autor/kanał: {byline}")
    published = getattr(doc, "published_on", None)
    if isinstance(published, datetime.date):
        parts.append(f"data publikacji: {published:%Y-%m-%d}")
    tags = getattr(doc, "tags", None)
    if isinstance(tags, str):
        countries = [tag.strip() for tag in tags.split(",") if tag.strip().startswith("kraj-")]
        if countries:
            parts.append("tagi krajów: " + ", ".join(countries[:8]))
    if periods:
        parts.append("okresy, o których mowa: " + ", ".join(periods))
    return "; ".join(parts)


TEMPORAL_CONTEXT_WINDOW = 220
COMPACT_DATE_RE = re.compile(
    r"(?<!\d)(?:0?[1-9]|[12]\d|3[01])[./-](?:0?[1-9]|1[0-2])"
    r"(?:[./-](?:\d{2}|\d{4}))?(?!\d)"
)


def _temporal_candidate_rows(document_id: int, text: str, raw: list[dict]) -> list[NerTemporalCandidate]:
    """Locate raw NER date/time mentions in the canonical text with local context."""
    lowered = text.casefold()
    cursors: dict[str, int] = {}
    located: list[tuple[int, int, str, str, str | None]] = [
        (match.start(), match.end(), "date", match.group(0), match.group(0))
        for match in COMPACT_DATE_RE.finditer(text)
    ]
    for entity in raw:
        entity_type = entity.get("label")
        raw_text = normalize_ner_text(entity.get("text") or "")
        if entity_type not in {"date", "time"} or not raw_text:
            continue
        key = raw_text.casefold()
        start = lowered.find(key, cursors.get(key, 0))
        if start < 0:
            start = lowered.find(key)
        if start >= 0:
            cursors[key] = start + len(raw_text)
            end = start + len(raw_text)
            if any(start < known_end and end > known_start for known_start, known_end, *_ in located):
                continue
        else:
            end = start
        located.append((
            start, end, entity_type, raw_text,
            normalize_ner_text(entity.get("lemma") or "") or None,
        ))

    rows = []
    for start, end, entity_type, raw_text, lemma in sorted(located, key=lambda item: item[0]):
        excerpt = (
            text[max(0, start - TEMPORAL_CONTEXT_WINDOW):min(len(text), end + TEMPORAL_CONTEXT_WINDOW)].strip()
            if start >= 0 else raw_text
        )
        rows.append(NerTemporalCandidate(
            document_id=document_id,
            entity_type=entity_type,
            raw_text=raw_text,
            lemma=lemma,
            char_start=start if start >= 0 else None,
            context_excerpt=excerpt,
        ))
    return rows


def _record_ner_availability(session, document_id: int, *, unavailable: bool) -> None:
    """Persist doc.ner_unavailable_at immediately (own commit) — see its column comment.

    Committed independently of the caller's transaction so the flag survives
    even when the caller rolls back after refresh_document_entities raises
    (e.g. a caller's except block).
    """
    value = datetime.datetime.utcnow() if unavailable else None
    values = {"ner_unavailable_at": value}
    if not unavailable:
        values["entities_checked_at"] = datetime.datetime.now()
    session.execute(
        update(Document).where(Document.id == document_id).values(**values),
    )
    session.commit()


def is_excluded(exclusions: list[NerExclusion], entity_type: str, entity_text: str,
                author: str | None, raw_terms: list[str] | None = None,
                document_id: int | None = None) -> bool:
    """True when an exclusion rule suppresses this entity.

    Matching is case-insensitive on the normalized base form and, when
    provided, its raw lemmas/surface variants. entity_type='*' matches all
    types; geogName/placeName rules remain interchangeable after place-label
    merging; scope='author' only applies when the document's author matches and
    scope='document' only for the rule's own document_id.
    """
    candidate_keys = {
        normalize_ner_text(value).casefold()
        for value in [entity_text, *(raw_terms or [])]
        if normalize_ner_text(value)
    }
    author_lower = normalize_ner_text(author or "").casefold()
    matching_types = {entity_type}
    if entity_type in {"geogName", "placeName"}:
        matching_types.update({"geogName", "placeName"})
    for exc in exclusions:
        if exc.entity_type != "*" and exc.entity_type not in matching_types:
            continue
        if normalize_ner_text(exc.entity_text).casefold() not in candidate_keys:
            continue
        if exc.scope == "global":
            return True
        if exc.scope == "document" and document_id is not None and exc.document_id == document_id:
            return True
        if (
            exc.scope == "author"
            and author_lower
            and normalize_ner_text(exc.author or "").casefold() == author_lower
        ):
            return True
    return False


def _apply_channel_glossary(session, document_id: int, text: str) -> tuple[str, Counter | None]:
    """The text with the document channel's glossary applied, plus the replacements made.

    The replacements are None when the document has no channel (byline), i.e. no glossary applies."""
    doc = session.get(Document, document_id)
    author = getattr(doc, "byline", None)
    if not isinstance(author, str) or not author.strip():
        return text, None
    rows = session.execute(
        select(NerChannelGlossaryEntry).where(func.lower(NerChannelGlossaryEntry.author) == author.strip().lower())
    ).scalars().all()
    entries = [
        GlossaryEntry(row.id, row.canonical_name, tuple(row.aliases or ()), bool(row.fuzzy))
        for row in rows if isinstance(row, NerChannelGlossaryEntry)
    ]
    if not entries:
        return text, Counter()
    result = apply_glossary(text, entries)
    if result.replacements:
        logger.info("NER channel glossary: %d replacements for doc %s (%s)", sum(result.replacements.values()),
                    document_id, ", ".join(f"{o}->{r}" for (_i, o, r) in list(result.replacements)[:10]))
    return result.text, result.replacements


def apply_channel_glossary_text(session, document_id: int, text: str) -> str:
    """The text with the document channel's glossary applied, for non-NER consumers (country detection).

    Same copy-only semantics as the NER refresh: the stored transcript never changes. Never raises —
    a glossary problem must not break tagging, the unmodified text is returned instead."""
    try:
        return _apply_channel_glossary(session, document_id, text)[0]
    except Exception:
        logger.warning("Channel glossary could not be applied for doc %s", document_id, exc_info=True)
        return text


def _record_glossary_replacements(session, document_id: int, groups: dict, replacements: Counter) -> None:
    """Audit the glossary replacements (replace semantics per document) and restore original variants."""
    if replacements is None:  # the document has no channel, so no glossary was ever consulted
        return
    session.execute(delete(NerGlossaryApplication).where(NerGlossaryApplication.document_id == document_id))
    if not replacements:
        return
    restore_original_variants(groups, replacements)
    session.add_all([
        NerGlossaryApplication(document_id=document_id, glossary_id=entry_id, original_text=original,
                               replacement_text=replacement, occurrences=count)
        for (entry_id, original, replacement), count in replacements.items()
    ])


def _add_place_mentions(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    """Fold gazetteer-detected place mentions (place_mention_gazetteer) into `groups` in place."""
    from library.place_mention_gazetteer import detect_place_mentions

    _merge_place_mentions(groups, detect_place_mentions(text, raw))


def _add_country_waters(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    """Fold lowercase water/country phrases into the document's place groups."""
    from library.country_waters import detect_country_waters

    _merge_place_mentions(groups, detect_country_waters(text, raw))


def _add_country_state_mentions(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    """Fold country adjectives paired with państwo into the document's place groups."""
    from library.country_state_mentions import detect_country_state_mentions

    _merge_place_mentions(groups, detect_country_state_mentions(text, raw))


def _add_person_mentions(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    """Supplement missing full person names and absorb overlapping NER fragments."""
    from library.person_mention_gazetteer import merge_person_mentions

    merge_person_mentions(groups, text, raw)


def _merge_place_mentions(groups: dict[tuple[str, str], dict], mentions: dict) -> None:
    """Merge supplemental counts and surface variants into existing or new places."""
    for name, surfaces in mentions.items():
        count = sum(surfaces.values())
        existing_key = next(
            (key for key in groups if key[0] in {"placeName", "geogName"} and key[1].casefold() == name.casefold()),
            None,
        )
        if existing_key is None:
            groups[("placeName", name)] = {"count": count, "variants": list(surfaces), "raw_lemmas": [name]}
            continue
        group = groups[existing_key]
        group["count"] += count
        for surface in surfaces:
            if surface not in group["variants"] and surface.casefold() != existing_key[1].casefold():
                group["variants"].append(surface)


def _add_attributed_media(session, groups: dict[tuple[str, str], dict], text: str) -> None:
    """Add registry media outlets named after "według" / "jak pisze" that the model missed."""
    from library.media_attribution import find_attributed_outlets, has_attribution, registry_media_outlets

    plain = strip_content_markers(strip_markdown_emphasis(text))
    if not has_attribution(plain):
        return
    found = find_attributed_outlets(plain, registry_media_outlets(session))
    if not found:
        return

    def key_of(value: str) -> str:
        return value.casefold().removeprefix("the ")

    # Whatever the model already reported under one of these spellings stays as it typed it.
    reported = {
        key_of(value) for key, group in groups.items() for value in (key[1], *group.get("variants", []))
    }
    for name, surfaces in found.items():
        if key_of(name) in reported or any(key_of(surface) in reported for surface in surfaces):
            continue
        groups[("orgName", name)] = {
            "count": sum(surfaces.values()), "variants": list(surfaces), "raw_lemmas": [name],
        }


# Organization acronyms the model reads as a place; a global placeName exclusion then dropped the mention.
_ORGANIZATION_ACRONYMS = ("NATO",)


def _retype_organization_acronyms(groups: dict[tuple[str, str], dict]) -> None:
    """Turn a place group made only of a known organization acronym into that organization."""
    for acronym in _ORGANIZATION_ACRONYMS:
        for key in [key for key in groups if key[0] in {"placeName", "geogName"}]:
            group = groups[key]
            if key[1].upper() != acronym or any(value != acronym for value in group.get("variants", [])):
                continue
            del groups[key]
            target = groups.setdefault(("orgName", acronym), {"count": 0, "variants": [], "raw_lemmas": [acronym]})
            target["count"] += group["count"]
            target["variants"] = list(dict.fromkeys([*target["variants"], *group.get("variants", [])]))


def _add_western_states(groups: dict[tuple[str, str], dict], text: str) -> None:
    """"kraje/państwa zachodnie" mention the bloc "Państwa Zachodu", though spaCy reports no entity."""
    from library.organization_mention_gazetteer import WESTERN_STATES, detect_western_states

    surfaces = detect_western_states(text)
    if not surfaces:
        return
    key = next(
        (key for key in groups if key[0] == "orgName" and key[1].casefold() == WESTERN_STATES.casefold()),
        ("orgName", WESTERN_STATES),
    )
    group = groups.setdefault(key, {"count": 0, "variants": [], "raw_lemmas": [WESTERN_STATES]})
    group["count"] += sum(surfaces.values())
    group["variants"] = list(dict.fromkeys([*group["variants"], *surfaces]))


def _add_slogan_countries(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    from library.slogan_countries import detect_slogan_countries

    _merge_place_mentions(groups, detect_slogan_countries(text, raw))


def _extend_places_to_registry_names(session, groups, text, raw):
    """Promote place fragments to registry organization names, atomically."""
    from copy import deepcopy

    from library.named_event_detector import capitalized_word_ends
    from library.organization_registry import find_organization_by_phrase

    try:
        updated = deepcopy(groups)
        seen = set()
        for mention in raw:
            if mention.get("label") not in {"geogName", "placeName"}:
                continue
            start, end = mention.get("start"), mention.get("end")
            if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(text):
                continue
            if (start, end) in seen:
                continue
            seen.add((start, end))
            forms = {str(mention.get(field) or "").casefold() for field in ("text", "lemma")}
            key = next((key for key, group in updated.items()
                        if key[0] in {"placeName", "geogName"} and forms.intersection(
                            value.casefold() for value in
                            [key[1], *group.get("variants", []), *group.get("raw_lemmas", [])])), None)
            if key is None:
                continue
            for phrase_end in reversed(capitalized_word_ends(text, end, 2)):
                phrase = text[start:phrase_end]
                organization = find_organization_by_phrase(session, phrase)
                if organization is None:
                    continue
                updated[key]["count"] -= 1
                if updated[key]["count"] <= 0:
                    del updated[key]
                name = organization.canonical_name
                group = updated.setdefault(("orgName", name), {"count": 0, "variants": [], "raw_lemmas": []})
                group["count"] += 1
                if phrase.casefold() != name.casefold() and phrase not in group["variants"]:
                    group["variants"].append(phrase)
                if name not in group["raw_lemmas"]:
                    group["raw_lemmas"].append(name)
                break
        groups.clear()
        groups.update(updated)
    except Exception:
        logger.exception("Failed to extend place mentions to organization names; retaining groups")


def _add_named_events(session, groups, text):
    """Fold detected event mentions into groups without partial updates on failure."""
    from copy import deepcopy

    from library.named_event_detector import detect_named_events
    from library.organization_registry import find_organization_by_phrase

    try:
        def lookup(phrase):
            organization = find_organization_by_phrase(session, phrase)
            return (organization.canonical_name, organization.id) if organization is not None else None

        events = detect_named_events(text, lookup)
        updated = deepcopy(groups)
        for name, event in events.items():
            group = updated.setdefault(("eventName", name), {"count": 0, "variants": [], "raw_lemmas": []})
            group["count"] += event["count"]
            group["variants"] = list(dict.fromkeys([*group["variants"], *event["variants"]]))
            group["raw_lemmas"] = list(dict.fromkeys([*group["raw_lemmas"], name]))
        groups.clear()
        groups.update(updated)
    except Exception:
        logger.exception("Failed to detect named events; retaining groups")


def _add_named_vessels(groups, text):
    """Retype vessel mentions atomically while preserving unrelated person mentions."""
    from copy import deepcopy

    from library.named_vessel_detector import detect_named_vessels

    try:
        vessels = detect_named_vessels(text)
        updated = deepcopy(groups)

        def normalized(value):
            return " ".join(value.split()).casefold()

        for name, vessel in vessels.items():
            group = updated.setdefault(("productName", name), {"count": 0, "variants": [], "raw_lemmas": []})
            group["count"] += vessel["count"]
            group["variants"] = list(dict.fromkeys([*group["variants"], *vessel["variants"]]))
            group["raw_lemmas"] = [name]
            phrases = {normalized(vessel["phrase"])}
            phrases.update(normalized(surface.split(maxsplit=1)[1]) for surface in vessel["variants"])
            for key, candidate in list(updated.items()):
                if key[0] not in {"persName", "orgName", "placeName", "geogName"}:
                    continue
                if any(normalized(value) in phrases for value in [key[1], *candidate.get("variants", [])]):
                    candidate["count"] = max(0, candidate["count"] - vessel["count"])
                    if candidate["count"] == 0:
                        del updated[key]
        groups.clear()
        groups.update(updated)
    except Exception:
        logger.exception("Failed to detect named vessels; retaining groups")


def _add_named_weapons(session, groups, text):
    """Add weapon names found after an indicator noun, keeping the whole phrase as a surface form.

    A matching person, organization or place group is the same mention mistyped by spaCy and is
    dropped. A name that belongs to a person of this document ("rakiety Muska") or to a typed
    organization of the registry ("samoloty Boeinga") is not a weapon.
    """
    from copy import deepcopy

    from library.named_weapon_detector import detect_named_weapons
    from library.organization_registry import resolve_alias

    try:
        updated = deepcopy(groups)
        persons = [
            word.casefold() for key, group in groups.items() if key[0] == "persName"
            for form in [key[1], *group.get("variants", [])] if len(form.split()) > 1
            for word in form.split()
        ]
        for name, weapon in detect_named_weapons(text).items():
            folded = name.casefold()
            if any(folded.startswith(word) and len(folded) - len(word) <= 3 for word in persons if len(word) > 2):
                continue
            organization = resolve_alias(session, name)
            if organization is not None and organization.organization_type:
                continue
            group = updated.setdefault(("productName", name), {"count": 0, "variants": [], "raw_lemmas": []})
            group["count"] = max(group["count"], weapon["count"])
            group["variants"] = list(dict.fromkeys([*group["variants"], *weapon["variants"]]))
            group["raw_lemmas"] = [name]
            for key, candidate in list(updated.items()):
                if key[0] in {"persName", "orgName", "placeName", "geogName"} and any(
                    " ".join(value.split()).casefold() == folded
                    for value in [key[1], *candidate.get("variants", [])]
                ):
                    del updated[key]
        groups.clear()
        groups.update(updated)
    except Exception:
        logger.exception("Failed to detect named weapons; retaining groups")


def _merge_lemma_split_places(groups: dict[tuple[str, str], dict]) -> list[tuple[str, str]]:
    """Fold a place group into another one that already lists its name as a surface variant.

    spaCy sometimes leaves one inflected mention unlemmatized ("Adenu", "Teksasu", "Mekki"),
    so it becomes a group of its own next to the properly lemmatized "Aden"/"Teksas"/"Mekka"
    whose `variants` already contain exactly that spelling. Left alone the split group is
    geocoded separately and can land on an unrelated village. Only same-type groups are merged;
    the group with more mentions survives. Returns the keys that were folded away.
    """
    removed: list[tuple[str, str]] = []
    keys = sorted(
        (key for key in groups if key[0] in {"placeName", "geogName"}),
        key=lambda key: (groups[key]["count"], key[1]),
    )
    for source_key in keys:
        if source_key in removed:
            continue
        name = source_key[1].casefold()
        target_key = next(
            (
                key for key in reversed(keys)
                if key != source_key and key[0] == source_key[0] and key not in removed
                and name in {value.casefold() for value in groups[key].get("variants", [])}
            ),
            None,
        )
        if target_key is None:
            continue
        source, target = groups[source_key], groups[target_key]
        target["count"] += source["count"]
        known = {value.casefold() for value in target.get("variants", [])}
        for value in [source_key[1], *source.get("variants", [])]:
            if value.casefold() not in known and value.casefold() != target_key[1].casefold():
                target.setdefault("variants", []).append(value)
                known.add(value.casefold())
        if source.get("raw_lemmas"):
            lemmas = target.setdefault("raw_lemmas", [])
            lemmas.extend(value for value in source["raw_lemmas"] if value not in lemmas)
        if evidence := source.get("prompt_evidence"):
            target["prompt_evidence"] = [*target.get("prompt_evidence", []), *evidence]
        if source.get("country_mentions"):
            mentions = target.setdefault("country_mentions", Counter())
            mentions.update(source["country_mentions"])
        del groups[source_key]
        removed.append(source_key)
    return removed


def _add_pseudonyms(groups, text):
    """Add explicit pseudonyms as persons, atomically and without external lookups."""
    from copy import deepcopy

    try:
        from library.pseudonym_detector import detect_pseudonyms

        updated = deepcopy(groups)
        for pair in detect_pseudonyms(text):
            name = pair["pseudonym"]
            occurrences = []
            for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE):
                surface = match.group()
                quoted = (text[max(0, match.start() - 1):match.start()] in {'"', "„", "“", "«", "'"}
                          and text[match.end():match.end() + 1] in {'"', "”", "»", "'"})
                if surface[0].isupper() or quoted:
                    occurrences.append(surface)
            variants = list(dict.fromkeys(occurrences))
            existing = next((key for key in updated if key[0] == "persName"
                             and key[1].casefold() == name.casefold()), None)
            if existing is not None:
                group = updated[existing]
                group["variants"] = list(dict.fromkeys([*group["variants"], *variants]))
                group["pseudonym"] = True
                continue
            wrong = [key for key in updated if key[0] in {"orgName", "placeName", "geogName"}
                     and key[1].casefold() == name.casefold()]
            count = max([1, len(occurrences), *(updated[key]["count"] for key in wrong)])
            for key in wrong:
                del updated[key]
            updated[("persName", name)] = {
                "count": count, "variants": variants, "raw_lemmas": [name], "pseudonym": True,
            }
        groups.clear()
        groups.update(updated)
    except Exception:
        logger.exception("Failed to detect pseudonyms; retaining groups")


def _apply_country_abbreviations(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Turn abbreviations the LLM confirmed as a country ("DRK" = Kongo) into that country's place group.

    spaCy types such an abbreviation as an organization or person (or misses it); here the group
    of that spelling is dropped and its mentions counted from the text go to a `placeName` group
    named after the country, the abbreviation staying as a surface form. Fails open.
    """
    from library.country_abbreviations import confirmed_country_abbreviations

    for abbreviation, info in confirmed_country_abbreviations(text, title, document_id).items():
        for key in [key for key in groups if key[1].casefold() == abbreviation.casefold()]:
            del groups[key]
        country = info["country"]
        existing_key = next(
            (key for key in groups if key[0] in {"placeName", "geogName"} and key[1].casefold() == country.casefold()),
            None,
        )
        group = groups.setdefault(existing_key or ("placeName", country), {
            "count": 0, "variants": [], "raw_lemmas": [country],
        })
        group["count"] += info["count"]
        if abbreviation not in group["variants"]:
            group["variants"].append(abbreviation)
        if version := info.get("prompt_version"):
            group.setdefault("prompt_evidence", []).append({
                "prompt_version": version, "forms": [abbreviation], "count": info["count"],
            })


def _apply_state_descriptors(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Count "królestwo"/"sułtanat"/"księstwo" as a mention of the fitting country named in the same chapter.

    The model must confirm the pair (see library/state_descriptor_countries.py); the descriptor
    stays a surface form of the country's `placeName` group, and the mentions are taken away from a
    NER group of the same spelling ("Królestwo" typed as organization or place). Fails open.
    """
    from library.state_descriptor_countries import confirmed_state_descriptors

    try:
        confirmed = confirmed_state_descriptors(text, title, document_id)
    except Exception:  # noqa: BLE001 — a classifier failure must never fail the entity refresh
        logger.warning("State descriptor step failed for document %s", document_id, exc_info=True)
        return
    for country, info in confirmed.items():
        remaining = info["count"]
        for key in [key for key in groups if key[0] in {"orgName", "placeName", "geogName"}
                    and key[1].casefold() in {variant.casefold() for variant in info["variants"]}]:
            taken = min(remaining, groups[key]["count"])
            groups[key]["count"] -= taken
            if groups[key]["count"] <= 0:
                del groups[key]
        existing_key = next(
            (key for key in groups if key[0] in {"placeName", "geogName"} and key[1].casefold() == country.casefold()),
            None,
        )
        group = groups.setdefault(existing_key or ("placeName", country), {
            "count": 0, "variants": [], "raw_lemmas": [country],
        })
        group["count"] += info["count"]
        if evidence := info.get("prompt_evidence"):
            group.setdefault("prompt_evidence", []).extend(evidence)
        for variant in info["variants"]:
            if variant not in group["variants"]:
                group["variants"].append(variant)


def _apply_generic_geo_heads(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Fold a bare "Zatoka"/"Morze"/"Cieśnina" into the document's only named feature of that kind.

    The model must confirm it from the sentences around the bare mentions (see library/generic_geo_heads.py);
    the bare spellings become surface forms of the named feature and its counts grow. Fails open.
    """
    from library.generic_geo_heads import merge_confirmed_heads

    try:
        merged = merge_confirmed_heads(groups, text, title, document_id)
    except Exception:  # noqa: BLE001 — a classifier failure must never fail the entity refresh
        logger.warning("Generic geographic head step failed for document %s", document_id, exc_info=True)
        return
    for bare, feature in merged:
        logger.info("NER folded bare %r into %r in doc %s", bare, feature, document_id)


def _apply_bare_stany(groups: dict[tuple[str, str], dict], document_id: int) -> None:
    """Fold capitalized bare forms of Stany into an existing document-local USA place group."""
    target_key = next(
        (key for key in groups if key[0] in {"placeName", "geogName"} and key[1] == "Stany Zjednoczone"),
        None,
    )
    if target_key is None:
        return
    forms = {"Stany", "Stanów", "Stanom", "Stanami", "Stanach"}
    target = groups[target_key]
    for key in list(groups):
        if key[0] not in {"placeName", "geogName"}:
            continue
        spellings = [key[1], *groups[key].get("variants", [])]
        if not all(form in forms for form in spellings):
            continue
        bare = groups.pop(key)
        target["count"] += bare["count"]
        if evidence := bare.get("prompt_evidence"):
            target["prompt_evidence"] = [*target.get("prompt_evidence", []), *evidence]
        for form in spellings:
            if form not in target.setdefault("variants", []):
                target["variants"].append(form)
        # Like generic geo heads, preserve target lemmas: copied lemmas could exclude the whole country.
        logger.info("NER folded bare %r into %r in doc %s", key[1], target_key[1], document_id)


def _apply_org_short_names(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Fold document-local organization prefixes only with contextual model confirmation."""
    try:
        from library.org_short_names import merge_confirmed_short_names

        merged = merge_confirmed_short_names(groups, text, title, document_id)
    except Exception:  # noqa: BLE001 — a classifier failure must never fail the entity refresh
        logger.warning("Organization short name step failed for document %s", document_id, exc_info=True)
        return
    for short, full in merged:
        logger.info("NER folded organization %r into %r in doc %s", short, full, document_id)


def _apply_org_descriptors(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Fold document-local organization descriptors only with contextual model confirmation."""
    try:
        from library.org_descriptors import merge_confirmed_descriptors

        merged = merge_confirmed_descriptors(groups, text, title, document_id)
    except (Exception, SystemExit):  # noqa: BLE001 — a classifier failure must never fail the entity refresh
        logger.warning("Organization descriptor step failed for document %s", document_id, exc_info=True)
        return
    for short, full in merged:
        logger.info("NER folded organization %r into %r in doc %s", short, full, document_id)


def _apply_common_word_media(
    groups: dict[tuple[str, str], dict], text: str, title: str, document_id: int,
) -> None:
    """Supplement NER with context-confirmed common-word media mentions."""
    try:
        from library.common_word_media import merge_confirmed_media

        merge_confirmed_media(groups, text, title, document_id)
    except (Exception, SystemExit):
        logger.warning("Common-word media step failed for document %s", document_id, exc_info=True)


def _fold_form(value: str) -> str:
    return unidecode(value or "").strip().casefold()


def _registry_surnames(session, spellings: set[str]) -> set[str]:
    """Match only colliding spellings to verified canonical last tokens, never aliases."""
    from library.db.models import Person

    if not spellings:
        return set()
    # Fold in Python: SQL lower/unaccent does not reproduce unidecode's folding.
    # A savepoint keeps a failed SELECT from poisoning the refresh transaction.
    try:
        with session.begin_nested():
            names = session.execute(
                select(Person.canonical_name).where(Person.wikidata_qid.is_not(None))
            ).scalars().all()
        return {
            _fold_form(tokens[-1]) for name in names
            if len(tokens := name.split()) > 1 and _fold_form(tokens[-1]) in spellings
        }
    except Exception:
        logger.warning("NER registry surname lookup failed; using person/place counts", exc_info=True)
        return set()


def _is_gazetteer_name(form: str) -> bool:
    from library.city_gazetteer import canonical_city_name
    from library.geo_feature_gazetteer import canonical_geo_feature_name
    from library.geopolitical_region_gazetteer import canonical_geopolitical_region_name
    from library.historical_state_gazetteer import canonical_historical_state_name
    from library.ner_normalization import canonical_country_for_surface
    from library.region_gazetteer import canonical_region_name

    # The Polish country gazetteer covers Jordania, but not its English name.
    # Preserve this geographic homonym even when Michael Jordan is registered.
    if _fold_form(form) == "jordan":
        return True
    return any(lookup(form) is not None for lookup in (
        canonical_country_for_surface, canonical_city_name, canonical_region_name,
        canonical_geo_feature_name, canonical_geopolitical_region_name, canonical_historical_state_name,
    ))


def _fold_places_into_registry_surnames(groups: dict, session) -> set[tuple]:
    collisions = {}
    places = {}
    for key, group in groups.items():
        if key[0] not in PLACE_TYPES:
            continue
        forms = [key[1], *group.get("variants", []), *group.get("raw_lemmas", [])]
        if any(len(form.split()) != 1 or _is_gazetteer_name(form) for form in forms):
            continue
        for form in (key[1], *group.get("variants", [])):
            places.setdefault(_fold_form(form), []).append(key)
    for key, group in groups.items():
        if key[0] != "persName":
            continue
        forms = [key[1], *group.get("variants", [])]
        if any(len(form.split()) != 1 for form in forms):
            continue
        for form in forms:
            folded = _fold_form(form)
            if folded in places and not _is_gazetteer_name(form):
                collisions.setdefault(key, {})[folded] = places[folded]
    surnames = _registry_surnames(session, {form for matches in collisions.values() for form in matches})
    winners = set()
    for key, matches in collisions.items():
        for form, place_keys in matches.items():
            if form not in surnames:
                continue
            for place_key in place_keys:
                place = groups.pop(place_key, None)
                if place is None:
                    continue
                person = groups[key]
                person["count"] += place["count"]
                for field in ("variants", "raw_lemmas"):
                    known = {value.casefold() for value in person.get(field, [])}
                    for value in place.get(field, []):
                        if value.casefold() not in known:
                            person.setdefault(field, []).append(value)
                            known.add(value.casefold())
                winners.add(key)
                logger.info("NER folded %s %r into registry surname persName %r", *place_key, key[1])
    return winners


def _drop_persons_named_like_places(groups: dict, session=None) -> list[str]:
    """Fold a one-word persName into the place group that has the same spelling in the same document.

    spaCy tags one word differently from sentence to sentence ("Marib" 3x person, 3x place in doc #11263) and the
    person branch then reaches Wikidata for a namesake ("Zayd ibn marib"). When the person group has no more
    mentions than the place group, the document talks about the place: its mentions and spellings move to the place
    group and the person group disappears before anything is resolved or stored. A full name (two or more words)
    is never touched, and a person that is mentioned more often than the place is kept.
    With a session, verified registry surnames take precedence over non-gazetteer places.
    """
    winners = _fold_places_into_registry_surnames(groups, session) if session is not None else set()
    place_by_form: dict[str, tuple] = {}
    for key, group in groups.items():
        if key[0] in PLACE_TYPES:
            for form in (key[1], *group.get("variants", [])):
                place_by_form.setdefault(_fold_form(form), key)
    dropped = []
    for key in list(groups):
        if key[0] != "persName" or key in winners:
            continue
        group = groups[key]
        forms = [key[1], *group.get("variants", [])]
        if any(len(form.split()) > 1 for form in forms):
            continue
        target_key = next((place_by_form[folded] for folded in map(_fold_form, forms) if folded in place_by_form), None)
        if target_key is None or group["count"] > groups[target_key]["count"]:
            continue
        target = groups[target_key]
        target["count"] += group["count"]
        for field in ("variants", "raw_lemmas"):
            known = {value.casefold() for value in target.get(field, [])}
            target.setdefault(field, []).extend(
                value for value in group.get(field, []) if value.casefold() not in known)
        del groups[key]
        dropped.append(key[1])
    return dropped


def _fold_registry_places_into_orgs(session, groups: dict) -> None:
    """A multi-word "place" that the registry knows as an organization of this text belongs to that group."""
    from library.organization_registry import resolve_alias

    if not any(key[0] == "orgName" for key in groups):
        return
    known = []
    for key in [key for key in groups if key[0] in ("geogName", "placeName") and len(key[1].split()) > 1]:
        forms = identity_variants(groups[key]) or [key[1]]
        matches = [resolve_alias(session, form) for form in dict.fromkeys([key[1], *forms])]
        ids = {match.id for match in matches if match is not None}
        if ids:
            known.append((key, forms, ids))
    if not known:
        return
    organizations: dict[int, tuple] = {}
    for key in [key for key in groups if key[0] == "orgName"]:
        organization = resolve_alias(session, key[1])
        if organization is not None:
            organizations.setdefault(organization.id, key)
    for key, forms, ids in known:
        target_key = next((organizations[i] for i in ids if i in organizations), None)
        if target_key is None:
            continue
        place, target = groups.pop(key), groups[target_key]
        target["count"] += place["count"]
        target["variants"] = list(dict.fromkeys([*target.get("variants", []), *forms]))


def _institution_rows(
    session, document_id: int, institutions: dict, rows: list, manual_names: set[str], exclusions: list,
    author: str | None, organization_confidence: dict,
) -> tuple[list[DocumentEntity], list[dict]]:
    """Rows for "(institution) (country)" entities; adds their registry links to ``organization_confidence``.

    Mentions are quoted ``scoped_mentions`` with ``mention_count`` 0 and no variants, so one country's
    "MSZ" never matches another's. Without a country the row stays unlinked.
    """
    from library.country_institutions import resolve_institution_organization

    taken = {row.entity_text.casefold() for row in rows if row.entity_type == "orgName"}
    result, provenance = [], []
    for name, entry in institutions.items():
        mentions = [mention for mention in entry["mentions"] if mention["form"].casefold() not in manual_names]
        if not mentions or name.casefold() in manual_names or name.casefold() in taken:
            continue
        forms = list(dict.fromkeys(mention["form"] for mention in mentions))
        if exclusions and is_excluded(exclusions, "orgName", name, author, raw_terms=forms, document_id=document_id):
            continue
        organization_id = None
        if entry["country"]:
            organization_id = resolve_institution_organization(session, name, entry).id
            organization_confidence.setdefault(name, (organization_id, CONFIDENCE_CANONICAL_MATCHED))
        result.append(DocumentEntity(
            document_id=document_id, entity_type="orgName", entity_text=name, mention_count=0,
            variants=[], scoped_mentions=mentions,
        ))
        provenance.append({"text": name, "variants": entry["explicit_forms"], "organization_id": organization_id})
    return result, provenance


def _apply_registry_products(session, doc, text, rows):
    if doc is None:
        return rows
    try:
        from library.product_detection import apply_product_plan, plan_product_mentions

        with session.begin_nested():
            plan = plan_product_mentions(session, doc, text)
            product_rows = apply_product_plan(session, doc, plan)
        removed = set(plan.removals)
        removed.update(row for update in plan.updates for row in update.aliases_to_merge)
        return list(dict.fromkeys([*(row for row in rows if row not in removed), *product_rows]))
    except (Exception, SystemExit):
        logger.warning("Product detection failed for document %s", doc.id, exc_info=True)
        return rows


def refresh_document_entities(session, document_id: int, text: str) -> list[DocumentEntity]:
    """Run NER on text and replace the document's rows in document_entities.

    Queues the changes on the session without committing (caller owns the
    transaction) and returns the new DocumentEntity rows. When the raw
    extraction comes back empty, a cheap /healthz probe (ner_client.is_available)
    tells apart two cases — genuinely no entities (probe OK: clears any stale
    doc.ner_unavailable_at, supplements registry concepts) vs. the service being down (probe
    fails: sets doc.ner_unavailable_at and raises NERServiceUnavailable). Both
    of those writes commit immediately, independent of the caller's
    transaction, so the flag survives even when the caller rolls back on the
    raised exception (e.g. a caller's except block). Existing
    document_entities rows are left untouched on both empty-extraction paths —
    "no fresh data" must never erase previously detected entities. Entities
    matched by an ner_exclusions rule (global, or author-scoped for the
    document's author) are dropped before persisting — they never reach
    person resolution or place verification. Rows with source='manual'
    (merge_document_entities()) are never deleted; a fresh NER group that
    collides with one is dropped instead of inserted.
    """
    # Entity refresh replaces a document's derived rows. It can be triggered by
    # the explicit Entities screen while the analysis worker is enriching the
    # same document. Serialize those refreshes across all application processes
    # before calling NER/LLM helpers; otherwise their deletes can deadlock.
    # The transaction-scoped PostgreSQL lock is released by the caller's commit
    # or rollback, matching this function's existing transaction contract.
    from library.llm_usage.context import document_usage_context

    with document_usage_context(document_id):
        session.execute(select(func.pg_advisory_xact_lock(22_004, document_id)))

        # Channel glossary: repair known speech-to-text slips in a COPY of the text (the stored
        # transcript is untouched); every later step works on the repaired copy so offsets agree.
        scoped_text = text  # Quotes must match the reader's original transcript.
        text, glossary_replacements = _apply_channel_glossary(session, document_id, text)
        text, ai_replacements = normalize_ai_forms(text)

        raw = extract_entities(text)
        if not raw:
            if is_available():
                _record_ner_availability(session, document_id, unavailable=False)
                # Registry detection needs no spaCy label, even on an empty extraction.
                doc = session.get(Document, document_id)
                concept_rows = []
                try:
                    from library.concept_detection import apply_concept_mentions
                    from library.entity_overrides import replay_manual_added_entities

                    with session.begin_nested():
                        replay_manual_added_entities(session, document_id, doc)
                        concept_rows = apply_concept_mentions(session, document_id, scoped_text)
                except (Exception, SystemExit):
                    logger.warning("Concept detection failed for document %s", document_id, exc_info=True)
                return _apply_registry_products(session, doc, scoped_text, concept_rows)
            _record_ner_availability(session, document_id, unavailable=True)
            raise NERServiceUnavailable(f"NER service unreachable while refreshing entities for document {document_id}")

        # Success: clear a stale unavailable flag as part of the caller's own
        # transaction (no isolated commit needed — unlike the branches above,
        # there is no exception here for the caller to roll back).
        doc = session.get(Document, document_id)
        if doc is not None:
            if doc.ner_unavailable_at is not None:
                doc.ner_unavailable_at = None
            doc.entities_checked_at = datetime.datetime.now()

        groups = aggregate_entities_detailed(raw)
        from library.org_ambiguous_words import drop_bare_groups

        drop_bare_groups(groups)
        _record_glossary_replacements(session, document_id, groups, glossary_replacements)
        restore_original_variants(groups, ai_replacements)

        # spaCy can miss outlet names containing digits (for example "France24").
        # Promote only known reporting sources that occur in an explicit grounded
        # attribution phrase; this is a deterministic NER supplement, not a guess.
        from library.information_provenance import extract_known_reporting_sources
        for source in extract_known_reporting_sources(text):
            key = ("orgName", source["canonical_name"])
            existing = groups.get(key)
            if existing is None:
                groups[key] = {"count": 1, "variants": [source["raw_mention"]]}
            else:
                existing["count"] += 1
                if source["raw_mention"] not in existing["variants"]:
                    existing["variants"].append(source["raw_mention"])

        # Places spaCy never reports (lowercase "królewca", the adjective-only
        # "obwód kaliningradzki", "przesmyk suwalski"): a closed, text-grounded list.
        _add_place_mentions(groups, text, raw)
        _add_country_waters(groups, text, raw)
        _add_country_state_mentions(groups, text, raw)
        _add_slogan_countries(groups, text, raw)
        _add_western_states(groups, text)
        _add_person_mentions(groups, text, raw)
        _extend_places_to_registry_names(session, groups, text, raw)
        _retype_organization_acronyms(groups)
        _add_attributed_media(session, groups, text)
        _add_named_events(session, groups, text)
        _add_named_vessels(groups, text)
        _add_named_weapons(session, groups, text)
        _add_pseudonyms(groups, text)

        # "Stanów Zjednoczonych Rosji" (a missing comma) is two countries, not one organization.
        for glued in _split_country_lists(groups):
            logger.info("NER split country list %r into separate countries in doc %s", glued, document_id)

        # Abbreviations shared with something else ("DRK": Kongo vs the German Red Cross) become the
        # country only when a contextual LLM check confirms it.
        _apply_country_abbreviations(groups, text, getattr(doc, "title", None) or "", document_id)
        # "Królestwo" after "Arabia Saudyjska" in the same chapter is that country (model-confirmed).
        _apply_state_descriptors(groups, text, getattr(doc, "title", None) or "", document_id)
        # A bare "Zatoka" next to the document's only named "Zatoka Perska" is that feature (model-confirmed).
        _apply_generic_geo_heads(groups, text, getattr(doc, "title", None) or "", document_id)
        _apply_bare_stany(groups, document_id)
        # "Marib" tagged as a person in some sentences and as a place in others is the place.
        for dropped in _drop_persons_named_like_places(groups, session=session):
            logger.info("NER dropped persName %r: the same spelling is a place in doc %s", dropped, document_id)

        merged_orgs = merge_compound_org_names(
            strip_content_markers(strip_markdown_emphasis(text)), groups,
        )
        # "Azjatyckiego Forum Współpracy Gospodarczej (APEC)": the model reads the full name as a place.
        _fold_registry_places_into_orgs(session, groups)
        _apply_org_short_names(groups, text, getattr(doc, "title", None) or "", document_id)
        _apply_org_descriptors(groups, text, getattr(doc, "title", None) or "", document_id)
        _apply_common_word_media(groups, text, getattr(doc, "title", None) or "", document_id)
        from library.country_institutions import fold_mivd_mentions

        fold_mivd_mentions(groups, scoped_text)
        if merged_orgs:
            logger.info("NER compound organization names merged %d groups for doc %s", len(merged_orgs), document_id)

        # Date/time mentions are not ordinary sidebar entities. Keep them as
        # grounded hints for the later timeline LLM stage.
        session.execute(delete(NerTemporalCandidate).where(
            NerTemporalCandidate.document_id == document_id,
        ))
        temporal_rows = _temporal_candidate_rows(document_id, text, raw)
        if temporal_rows:
            session.add_all(temporal_rows)

        exclusions = list(session.execute(select(NerExclusion)).scalars().all())
        if exclusions:
            author = getattr(doc, "byline", None)
            for key, group in groups.items():
                mentions = group.get("country_mentions", {})
                removed = {
                    mention for mention in mentions
                    if mention[2] and is_excluded(
                        exclusions, key[0], mention[0], author,
                        raw_terms=[mention[1]], document_id=document_id,
                    )
                }
                if not removed:
                    continue
                # A term shared with a retained mention must keep its original
                # whole-group exclusion semantics (even if its spelling differs).
                retained_terms = {
                    value.casefold() for mention in mentions if mention not in removed
                    for value in mention[:2]
                }
                removed_terms = {
                    value.casefold() for mention in removed for value in mention[:2]
                } - retained_terms
                other_terms = [
                    value for value in [*group.get("raw_lemmas", []), *group.get("variants", [])]
                    if value.casefold() not in removed_terms
                ]
                if is_excluded(exclusions, key[0], key[1], author,
                               raw_terms=other_terms, document_id=document_id):
                    continue  # The ordinary check below still drops the whole group.
                group["count"] -= sum(mentions[mention] for mention in removed)
                for field in ("raw_lemmas", "variants"):
                    group[field] = [value for value in group.get(field, []) if value.casefold() not in removed_terms]
                for mention in removed:
                    del mentions[mention]
            excluded = [
                key
                for key, group in groups.items()
                if group["count"] == 0 or is_excluded(
                    exclusions,
                    key[0],
                    key[1],
                    author,
                    raw_terms=[*group.get("raw_lemmas", []), *identity_variants(group)],
                    document_id=document_id,
                )
            ]
            for key in excluded:
                del groups[key]
            if excluded:
                logger.info("NER exclusions dropped %d entities for doc %s: %s",
                            len(excluded), document_id, [k[1] for k in excluded])

        # Faza 6: human-approved lemma-keyed corrections (ner_corrections table) —
        # runs after exclusions (junk is gone first) and before org-registry
        # resolution below (a correction can retype orgName -> geogName/placeName,
        # which must not have already created a bogus Organization row).
        from library.ner_corrections import apply_ner_corrections

        before_corrections = {key: dict(group) for key, group in groups.items()}
        apply_ner_corrections(session, document_id, groups, getattr(doc, "byline", None))
        for key, group in groups.items():
            if key[0] == "orgName" and group != before_corrections.get(key):
                group["manual"] = True

        # "MSZ", "Ministerstwo Obrony", "rząd": one organization per country, decided per mention.
        # Replaces those NER groups before any organization is resolved by its bare name.
        from library.country_institutions import extract_institutions

        institutions = extract_institutions(
            groups, scoped_text, document_id=document_id,
            document_type=getattr(doc, "document_type", None), is_private=getattr(doc, "is_private", True),
        )

        folded_places = _merge_lemma_split_places(groups)
        if folded_places:
            logger.info("NER place lemma splits folded for doc %s: %s", document_id, [k[1] for k in folded_places])

        # spaCy occasionally labels a capitalized common noun as persName. Verify
        # only ambiguous one-word candidates with cheap, batched Bielik calls.
        # Fail open: malformed/unavailable LLM results leave entities untouched.
        from library.person_context_classifier import classify_single_word_person_candidates, explicit_media_candidates

        for name in list(explicit_media_candidates(groups, scoped_text)):
            person_key = ("persName", name)
            org_key = ("orgName", name)
            person_group = groups[person_key]
            if is_excluded(exclusions, "orgName", name, getattr(doc, "byline", None),
                           raw_terms=identity_variants(person_group), document_id=document_id):
                continue
            groups.pop(person_key)
            target = groups.setdefault(org_key, person_group)
            if target is not person_group:
                target["count"] += person_group["count"]
                target["variants"] = list(dict.fromkeys([*target["variants"], *person_group["variants"]]))
            target["explicit_media"] = True

        classifications = classify_single_word_person_candidates(
            text,
            getattr(doc, "title", None) or "",
            groups,
            document_id,
        )
        # Resolve country senses before the person verdicts remove their groups.
        from library.entity_sense_classifier import apply_country_sense

        sense_results = apply_country_sense(groups, text, getattr(doc, "title", None) or "", document_id)
        if sense_results:
            session.add_all([
                NerContextClassification(
                    document_id=document_id, entity_type="persName", entity_text=result["entity_text"],
                    predicted_class="country" if result["sense"] == "kraj" else result["sense"],
                    confidence=result["confidence"], rationale=result["rationale"],
                    context_excerpt=result["context"][:2000], model=result["provider"][:100],
                    dropped=result["dropped"], prompt_version=result.get("prompt_version"),
                )
                for result in sense_results
            ])
        if classifications:
            session.add_all([
                NerContextClassification(
                    document_id=document_id,
                    entity_type="persName",
                    entity_text=result["entity_text"],
                    predicted_class=result["predicted_class"],
                    confidence=result["confidence"],
                    rationale=result["rationale"],
                    context_excerpt=result["context"][:2000],
                    model=result["model"],
                    dropped=result["dropped"],
                    prompt_version=result.get("prompt_version"),
                    confirmation_prompt_version=result.get("confirmation_prompt_version"),
                )
                for result in classifications
            ])
            dropped_by_context = [result["key"] for result in classifications if result["dropped"]]
            for key in dropped_by_context:
                groups.pop(key, None)
            if dropped_by_context:
                logger.info(
                    "Context verification dropped %d false person entities for doc %s: %s",
                    len(dropped_by_context),
                    document_id,
                    [key[1] for key in dropped_by_context],
                )

        from library.org_context_classifier import classify_suspicious_org_candidates

        org_classifications = classify_suspicious_org_candidates(
            session, text, getattr(doc, "title", None) or "", groups, document_id,
        )
        if org_classifications:
            session.add_all([
                NerContextClassification(
                    document_id=document_id,
                    entity_type="orgName",
                    entity_text=result["entity_text"],
                    predicted_class=result["predicted_class"],
                    confidence=result["confidence"],
                    rationale=result["rationale"],
                    context_excerpt=result["context"][:2000],
                    model=result["model"],
                    dropped=result["dropped"],
                    prompt_version=result.get("prompt_version"),
                    confirmation_prompt_version=result.get("confirmation_prompt_version"),
                )
                for result in org_classifications
            ])
            dropped_by_context = [result["key"] for result in org_classifications if result["dropped"]]
            for key in dropped_by_context:
                groups.pop(key, None)
            if dropped_by_context:
                logger.info(
                    "Context verification dropped %d false organization entities for doc %s: %s",
                    len(dropped_by_context),
                    document_id,
                    [key[1] for key in dropped_by_context],
                )

        from library.org_person_classifier import PHRASE, classify_org_person_candidates

        # Protect surviving manual organizations before an automatic retype can
        # create a person with the same identity. Review decisions replay below.
        manual_rows = (
            session.query(DocumentEntity)
            .filter(DocumentEntity.document_id == document_id, DocumentEntity.source == "manual")
            .all()
        )
        manual_org_names = {
            name.casefold() for row in manual_rows if row.entity_type == "orgName"
            for name in [row.entity_text, *(row.variants or [])]
        }
        person_candidates = {
            key: group for key, group in groups.items()
            if not manual_org_names.intersection(
                name.casefold() for name in [key[1], *identity_variants(group)]
            )
        }
        org_person_results = classify_org_person_candidates(
            session, text, getattr(doc, "title", None) or "", person_candidates, document_id,
            document_type=getattr(doc, "document_type", None),
        )
        approved_org_names = set()
        if any(result["dropped"] and result["predicted_class"] == PHRASE for result in org_person_results):
            approved_entities = session.scalars(
                select(DocumentEntity)
                .join(DocumentOrganization, DocumentOrganization.document_entity_id == DocumentEntity.id)
                .where(DocumentOrganization.document_id == document_id, DocumentOrganization.review_status == "approved")
            ).all()
            approved_org_names = {
                name.casefold() for row in approved_entities for name in [row.entity_text, *(row.variants or [])]
            }
        for result in org_person_results:
            key = result["key"]
            if result["dropped"] and result["predicted_class"] == PHRASE:
                group = person_candidates.get(key)
                protected = group is not None and approved_org_names.intersection(
                    name.casefold() for name in [key[1], *identity_variants(group)]
                )
                result["dropped"] = group is not None and not protected and groups.pop(key, None) is not None
                continue
            converted = result["dropped"] and key in groups
            if converted and exclusions:
                group = groups[result["key"]]
                converted = not is_excluded(
                    exclusions, "persName", result["entity_text"], getattr(doc, "byline", None),
                    raw_terms=[*group.get("raw_lemmas", []), *identity_variants(group)],
                    document_id=document_id,
                )
            if converted:
                group = groups.pop(result["key"])
                target_key = ("persName", result["entity_text"])
                if version := result.get("prompt_version"):
                    group["prompt_evidence"] = [*group.get("prompt_evidence", []), {
                        "kind": "org_person", "form": result["entity_text"], "prompt_version": version,
                        "confirmation_prompt_version": result.get("confirmation_prompt_version"),
                    }]
                if target_key in groups:
                    target = groups[target_key]
                    target["count"] += group["count"]
                    # Same accumulated fields as apply_ner_corrections.
                    for field in ("variants", "raw_lemmas", "descriptor_variants"):
                        if field in group:
                            target[field] = list(dict.fromkeys([*target.get(field, []), *group[field]]))
                    if evidence := group.get("prompt_evidence"):
                        target.setdefault("prompt_evidence", []).extend(evidence)
                else:
                    groups[target_key] = group
            result["dropped"] = converted
        if org_person_results:
            session.add_all([NerContextClassification(
                document_id=document_id, entity_type="orgName", entity_text=result["entity_text"],
                predicted_class=result["predicted_class"][:20], confidence=result["confidence"],
                rationale=result["rationale"], context_excerpt=result["context"][:2000],
                model=result["model"], dropped=result["dropped"],
                prompt_version=result.get("prompt_version"),
                confirmation_prompt_version=result.get("confirmation_prompt_version"),
            ) for result in org_person_results])

        # orgName groups: merge same-organization spelling splits within this one
        # NER result (e.g. "Interia"/"Interii" both present as separate lemma
        # groups), then resolve each merged group against the global organizations
        # registry (docs/adr/adr-038-organization-registry-global-aliases.md). entity_text for orgName
        # becomes the registry's canonical_name so /webpage, /read and chapter
        # filtering never show the same organization twice.
        drop_bare_groups(groups)
        org_keys = [key for key in groups if key[0] == "orgName"]
        organization_confidence: dict[str, tuple[int, str]] = {}
        if org_keys:
            @cache
            def alias_template():
                return load_active_prompt(ORGANIZATION_ALIAS_TASK, ORGANIZATION_ALIAS_TASK)

            @cache
            def nominative_template():
                return load_active_prompt(org_nominative.TASK, org_nominative.TASK)

            nominative_calls = []

            def nominative_of(name, evidence):
                if len(nominative_calls) >= org_nominative.MAX_CALLS_PER_DOCUMENT:
                    return None
                nominative_calls.append(name)
                return org_nominative.propose_nominative(
                    name, text, getattr(doc, "title", None) or "", document_id=document_id,
                    get_template=nominative_template, evidence=evidence,
                )

            org_groups_by_name = {key[1]: groups[key] for key in org_keys}
            merged_org_groups = merge_ner_groups(org_groups_by_name)
            from library.org_parenthetical_names import merge_parenthetical_names

            merge_parenthetical_names(session, merged_org_groups, text)
            for key in org_keys:
                del groups[key]
            for name, group in merged_org_groups.items():
                # Any orgName text (a short all-caps abbreviation like "RSF", or a
                # full multi-word name that happens to collide with an unrelated
                # organization's name — e.g. "Africa Corps" meaning either the
                # Russian 2023+ formation or a rendering of WWII's "Afrika
                # Korps") can have more than one known meaning. This lookup is
                # cheap (organization_ambiguous_aliases is small and indexed) and
                # returns nothing for the vast majority of names, which never had
                # a collision curated for them — it is never a global alias, so
                # the LLM only sees the approved local candidates and may decline
                # to choose. Ordinary, uncontested names fall straight through to
                # the deterministic registry path below.
                #
                # The group is named after spaCy's lemma, which for proper names is
                # often still inflected ("Kongresie"), so the curated alias is looked
                # up under the name AND every surface variant.
                ambiguous_form, candidates = ambiguous_alias_candidates_for_forms(
                    session, [name, *identity_variants(group)],
                )
                alias_evidence = {}
                nominative_evidence = {}
                organization = select_ambiguous_alias_candidate_with_llm(
                    text, getattr(doc, "title", "") or "", ambiguous_form or name, candidates,
                    extra_context=_organization_document_context(
                        doc, historical_periods(session, doc, [name, *identity_variants(group)]),
                    ),
                    get_template=alias_template, evidence=alias_evidence,
                )
                confidence = CONFIDENCE_CONTEXT_LLM_MATCHED
                if organization is None and len(candidates) >= 2:
                    # A name with several curated meanings that the context did not
                    # settle stays UNRESOLVED: no global alias, no new registry row.
                    # The entity is kept (unlinked) so a reviewer can pick the meaning.
                    logger.info("Organization %r left unresolved in doc %s: ambiguous alias %r",
                                name, document_id, ambiguous_form)
                elif organization is None and is_generic_group(name, identity_variants(group)):
                    # A bare common noun ("trybunał") names no one organization: never a registry row or alias.
                    logger.info("Organization %r left unresolved in doc %s: generic noun", name, document_id)
                elif organization is None:
                    options = {}
                    if group.get("inflected_only"):
                        options["nominative"] = partial(nominative_of, evidence=nominative_evidence)
                    organization, confidence = resolve_or_create(session, name, identity_variants(group), **options)
                canonical_name = organization.canonical_name if organization is not None else name
                merged_key = ("orgName", canonical_name)
                existing = groups.get(merged_key)
                surface_forms = [name, *group["variants"]]
                if existing is not None:
                    existing["count"] += group["count"]
                    combined = dict.fromkeys(existing["variants"])
                    for value in surface_forms:
                        if value.casefold() != canonical_name.casefold():
                            combined.setdefault(value, None)
                    existing["variants"] = list(combined)
                else:
                    distinct_variants = dict.fromkeys(
                        value for value in surface_forms if value.casefold() != canonical_name.casefold()
                    )
                    groups[merged_key] = {"count": group["count"], "variants": list(distinct_variants)}
                if group.get("descriptor_variants"):
                    result = groups[merged_key]
                    result["descriptor_variants"] = list(dict.fromkeys([
                        *result.get("descriptor_variants", []), *group["descriptor_variants"],
                    ]))
                evidence = list(group.get("prompt_evidence", []))
                if alias_evidence:
                    evidence.append(alias_evidence)
                if nominative_evidence:
                    evidence.append({**nominative_evidence, "organization_id": organization.id})
                if evidence:
                    groups[merged_key].setdefault("prompt_evidence", []).extend(evidence)
                if organization is not None:
                    organization_confidence.setdefault(canonical_name, (organization.id, confidence))

        # Highlight 'Gazecie "The Telegraph"' as one mention. After registry resolution, so
        # that the generic word never becomes an organization alias.
        add_media_head_variants(groups, scoped_text)

        # Manually merged rows (source='manual', set by merge_document_entities())
        # survive the refresh. A fresh NER group colliding with one on
        # (entity_type, casefold(entity_text)/variants) is dropped instead of
        # inserted — otherwise it would either duplicate the merged name or
        # violate the (document_id, entity_type, entity_text) unique constraint.
        # Manual counts and variants remain untouched; only chapter-scoped
        # mention evidence is recomputed after all decision replays below.
        manual_keys_by_type: dict[str, set[str]] = {}
        for manual_row in manual_rows:
            names = {manual_row.entity_text.casefold(), *(v.casefold() for v in (manual_row.variants or []))}
            manual_keys_by_type.setdefault(manual_row.entity_type, set()).update(names)

        colliding_keys = [
            key for key in groups
            if key[1].casefold() in manual_keys_by_type.get(key[0], set())
            or any(v.casefold() in manual_keys_by_type.get(key[0], set()) for v in identity_variants(groups[key]))
        ]
        for key in colliding_keys:
            del groups[key]
        if colliding_keys:
            logger.info(
                "Skipped %d NER groups colliding with manually merged entities for doc %s: %s",
                len(colliding_keys), document_id, [key[1] for key in colliding_keys],
            )

        # Refreshes must not silently erase human decisions.  Explicitly approved
        # organization links (and links backed by a manual entity merge) survive;
        # every automatic row removed below gets an immutable audit record.
        from library.relationship_audit import audit_removals

        removable_entities = session.execute(select(DocumentEntity).where(
            DocumentEntity.document_id == document_id,
            DocumentEntity.source != "manual",
        )).scalars().all()
        previous_scoped = {
            (row.entity_type, row.entity_text):
                [m for m in (row.scoped_mentions or []) if not m.get("exclusive")] or None
            for row in removable_entities
        }
        # A scoped-only target may have no fresh NER group. Keep its row and link
        # until the sense step finishes, including when both providers fail.
        from library.org_ambiguous_words import target_rows

        retained_targets = [row for row in target_rows(session, document_id, removable_entities)
                            if row.source == "ner" and (row.scoped_mentions or row.mention_count == 0)
                            and (row.entity_type, row.entity_text) not in groups]
        retained_ids = {row.id for row in retained_targets}
        removable_entities = [row for row in removable_entities if row not in retained_targets]
        audit_removals(session, document_id, "entity", "ner_refresh", removable_entities, lambda row: {
            "entity_type": row.entity_type, "entity_text": row.entity_text,
            "variants": row.variants or [], "source": row.source,
        })
        removable_org_links = []
        manual_entity_ids = {row.id for row in manual_rows}
        for link in session.execute(select(DocumentOrganization).where(
            DocumentOrganization.document_id == document_id,
        )).scalars().all():
            if (link.review_status == "approved" or link.document_entity_id in manual_entity_ids
                    or link.document_entity_id in retained_ids):
                continue
            removable_org_links.append(link)
        audit_removals(session, document_id, "organization", "ner_refresh", removable_org_links, lambda row: {
            "organization_id": row.organization_id, "document_entity_id": row.document_entity_id,
            "confidence": row.confidence, "review_status": row.review_status,
        })
        for link in removable_org_links:
            session.delete(link)
        for row in removable_entities:
            session.delete(row)
        # Flush deletes before adding the replacement rows.  Without this explicit
        # boundary SQLAlchemy may INSERT an unchanged key (for example EDF) before
        # its old derived row is deleted, violating the per-document unique key.
        session.flush()
        rows = [
            DocumentEntity(
                document_id=document_id,
                entity_type=entity_type,
                entity_text=entity_text,
                mention_count=group["count"],
                scoped_mentions=previous_scoped.get((entity_type, entity_text)),
                prompt_evidence=group.get("prompt_evidence") or None,
                variants=group["variants"],
            )
            for (entity_type, entity_text), group in sorted(
                groups.items(), key=lambda kv: (-kv[1]["count"], kv[0]),
            )
        ]
        from library.coordinated_geo_features import refresh_mentions as refresh_geo_mentions

        rows.extend(refresh_geo_mentions(
            [*rows, *manual_rows], scoped_text, document_id, exclusions, getattr(doc, "byline", None),
        ))
        institution_rows, institution_groups = _institution_rows(
            session, document_id, institutions, rows, manual_keys_by_type.get("orgName", set()), exclusions,
            getattr(doc, "byline", None), organization_confidence,
        )
        rows.extend(institution_rows)
        session.add_all(rows)
        if organization_confidence:
            session.flush()
            rows_by_key = {(row.entity_type, row.entity_text): row for row in rows}
            preserved_organization_ids = set(session.scalars(select(DocumentOrganization.organization_id).where(
                DocumentOrganization.document_id == document_id,
            )).all())
            for entity_text, (organization_id, confidence) in organization_confidence.items():
                if organization_id in preserved_organization_ids:
                    continue
                row = rows_by_key.get(("orgName", entity_text))
                # A candidate may be removed later in the NER pipeline (for
                # example by an exclusion rule).  Do not recreate an orphaned
                # DocumentOrganization link for an entity that is no longer in
                # the final result set.
                if row is None:
                    continue
                session.add(DocumentOrganization(
                    document_id=document_id,
                    organization_id=organization_id,
                    document_entity_id=row.id,
                    confidence=confidence,
                ))

        organization_groups = [
            {
                "text": entity_text,
                "variants": group["variants"],
                "organization_id": organization_confidence.get(entity_text, (None, None))[0],
            }
            for (entity_type, entity_text), group in groups.items()
            if entity_type == "orgName"
        ] + institution_groups
        people = [row.entity_text for row in rows if row.entity_type == "persName"]
        if doc is not None:
            from library.information_provenance import refresh_ner_cited_sources

            refresh_ner_cited_sources(session, doc, text, organization_groups, people=people)
        # After a reopen-for-editing every place row is fresh NER output; re-apply the
        # human renames/merges/deletions recorded in entity_review_decisions so those
        # corrections of the automation are not lost with the derived data.
        session.flush()
        from library.entity_overrides import (
            replay_manual_added_entities, replay_manual_organization_decisions, replay_manual_place_decisions,
            replay_entity_relevance_decisions, replay_product_merges,
        )

        replay_manual_place_decisions(session, document_id, doc)
        replay_manual_organization_decisions(session, document_id)
        replay_manual_added_entities(session, document_id, doc)
        replay_product_merges(session, document_id)
        replay_entity_relevance_decisions(session, document_id, doc)
        try:
            from library.concept_detection import apply_concept_mentions

            with session.begin_nested():
                concept_rows = apply_concept_mentions(session, document_id, scoped_text)
            rows.extend(concept_rows)
        except (Exception, SystemExit):
            logger.warning("Concept detection failed for document %s", document_id, exc_info=True)
        rows = _apply_registry_products(session, doc, scoped_text, rows)
        # Named facilities are semantic entities assembled from a recognised object
        # type and a NER place ("elektrownia jądrowa Gravelines"), not an extra
        # spaCy label.  Flush first so their links can safely refer to new place rows.
        session.flush()
        from library.facility_service import refresh_document_facilities

        refresh_document_facilities(session, document_id, scoped_text)
        try:
            from library.org_bare_heads import refresh_scoped_mentions

            session.flush()
            final_rows = session.execute(select(DocumentEntity).where(
                DocumentEntity.document_id == document_id,
            )).scalars().all()
            refresh_scoped_mentions(final_rows, scoped_text, title=doc.title if doc else "", document_id=document_id)
        except (Exception, SystemExit):  # Scoped evidence must never prevent an entity refresh.
            logger.warning("Bare-head refresh failed for document %s", document_id, exc_info=True)
        try:
            from library.person_title_mentions import refresh_title_mentions

            session.flush()
            final_rows = session.execute(select(DocumentEntity).where(
                DocumentEntity.document_id == document_id,
            )).scalars().all()
            refresh_title_mentions(
                final_rows, scoped_text, title=doc.title if doc else "", document_id=document_id,
                document_type=getattr(doc, "document_type", None), is_private=getattr(doc, "is_private", True),
            )
        except (Exception, SystemExit):  # Scoped evidence must never prevent an entity refresh.
            logger.warning("Person title refresh failed for document %s", document_id, exc_info=True)
        try:
            from library.org_ambiguous_words import refresh_mentions

            session.flush()
            final_rows = session.execute(select(DocumentEntity).where(
                DocumentEntity.document_id == document_id,
            )).scalars().all()
            sense_succeeded = refresh_mentions(session, document_id, final_rows, scoped_text, doc, exclusions)
            for row in retained_targets:
                if row in final_rows and sense_succeeded:
                    row.mention_count = 0
            empty_targets = [row for row in retained_targets if sense_succeeded and row in final_rows
                             and row.source == "ner" and not row.scoped_mentions]
            if empty_targets:
                links = session.scalars(select(DocumentOrganization).where(
                    DocumentOrganization.document_id == document_id,
                    DocumentOrganization.document_entity_id.in_([row.id for row in empty_targets]),
                )).all()
                approved_ids = {link.document_entity_id for link in links if link.review_status == "approved"}
                empty_targets = [row for row in empty_targets if row.id not in approved_ids]
                empty_ids = {row.id for row in empty_targets}
                removed_links = [link for link in links if link.document_entity_id in empty_ids]
                audit_removals(session, document_id, "organization", "ner_refresh", removed_links, lambda link: {
                    "organization_id": link.organization_id, "document_entity_id": link.document_entity_id,
                    "confidence": link.confidence, "review_status": link.review_status,
                })
                audit_removals(session, document_id, "entity", "ner_refresh", empty_targets, lambda row: {
                    "entity_type": row.entity_type, "entity_text": row.entity_text,
                    "variants": row.variants or [], "source": row.source,
                })
                for link in removed_links:
                    session.delete(link)
                for row in empty_targets:
                    session.delete(row)
                    final_rows.remove(row)
            rows.extend(row for row in final_rows if row not in rows and row.source == "ner")
        except (Exception, SystemExit):
            logger.warning("Ambiguous-word refresh failed for document %s", document_id, exc_info=True)
        try:
            from library.public_broadcasters import apply_public_broadcasters

            session.flush()
            apply_public_broadcasters(session.execute(select(DocumentEntity).where(
                DocumentEntity.document_id == document_id,
            )).scalars().all(), scoped_text)
        except (Exception, SystemExit):
            logger.warning("Public broadcaster mentions failed for document %s", document_id, exc_info=True)
        # "rozmów Moskwy z Waszyngtonem" are governments, "w Moskwie" is the city: decided per mention.
        try:
            from library.capital_metonymy import apply_capital_metonymy

            session.flush()
            with session.begin_nested():
                final_rows = session.execute(select(DocumentEntity).where(
                    DocumentEntity.document_id == document_id,
                )).scalars().all()
                before = list(final_rows)
                final_rows = apply_capital_metonymy(session, document_id, before, scoped_text, doc, exclusions)
            rows = [row for row in rows if row not in before or row in final_rows]
            rows.extend(row for row in final_rows if row not in before)  # only rows this step created
        except (Exception, SystemExit):
            logger.warning("Capital metonymy failed for document %s", document_id, exc_info=True)
        return rows


def _wikipedia_url_from_links(links) -> str | None:
    """Wikipedia article among an organization's ``links`` (imported lazily: organization_location pulls in the geocoder)."""
    from library.organization_location import wikipedia_url

    return wikipedia_url(links)


def get_document_entities(session, document_id: int) -> dict[str, list[dict]]:
    """Return the document's stored entities grouped by type, alphabetically.

    Shape: {"persName": [{"text", "count"}, ...], "geogName": [...], "placeName": [...]}.
    Place entities checked by stage-3 verification additionally carry
    "verified" (bool) and — when the geocoder resolved them — "lat"/"lon"/
    "display_name"; entities never checked have no "verified" key. Place
    entities matched to linear infrastructure (infra_geometries, Overpass)
    carry "pipeline": {"kind", "substance", "name", "geojson"}.
    Person entities resolved by stage-4 (document_persons link with
    raw_mention == entity_text) carry "person_id"/"canonical_name"/
    "person_description"/"wikidata_qid"/"confidence".
    Organization entities resolved to the global registry additionally carry
    "organization_description" (Organization.description, e.g. "EDF — francuski
    operator energetyczny"; None until someone fills it in via PATCH
    /organizations/<id> or the backfill script).
    geogName/placeName/orgName entities additionally carry "is_country" (bool)
    — country_gazetteer.canonical_country_name() on entity_text (the whole
    entity_text must BE a country, not merely contain one as a substring —
    detect_countries() was tried here first and wrongly flagged "Port Sudan"/
    "Al-Faszirze Emiraty" as countries because they contain "Sudan"/"Emiraty";
    it's deliberately a candidate generator elsewhere, e.g.
    article_tagging.extract_countries_hybrid()'s LLM-filtered prescreen, but
    that over-matching is wrong for an exact-identity check), the same check
    place_verification.py uses to skip geocoding a country. Callers use it to
    keep country mentions out of "Miejsca"/"Organizacje": they belong to the
    separate, LLM-vetted kraj-* tag pipeline (article_tagging.extract_countries_hybrid),
    not this NER-derived list.
    """
    from library.country_gazetteer import canonical_country_name, slug_to_name
    from library.db.models import (
        DocumentFacility,
        DocumentInformationSource,
        DocumentOrganization,
        InfraGeometry,
        OrganizationCountry,
    )
    from library.person_registry import get_document_persons, person_link_for_mention

    rows = (
        session.query(DocumentEntity)
        .filter(DocumentEntity.document_id == document_id)
        .order_by(DocumentEntity.entity_text)
        .all()
    )
    document_person_links = get_document_persons(session, document_id)
    persons_by_mention = {p["raw_mention"]: p for p in document_person_links}
    source_links = session.scalars(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == document_id,
        DocumentInformationSource.role.in_(("cited", "original_reporting")),
        DocumentInformationSource.review_status != "rejected",
    )).all()
    sources_by_name = {}
    # Original reporting goes last, so it wins when the same source also has a plain "cited" row.
    for link in sorted(source_links, key=lambda row: row.role == "original_reporting"):
        for name in [link.source.canonical_name, link.raw_mention]:
            sources_by_name[normalize_ner_text(name).casefold()] = link
    organization_links_by_entity = {
        link.document_entity_id: link
        for link in session.scalars(select(DocumentOrganization).where(
            DocumentOrganization.document_id == document_id,
        )).all()
    }
    facilities = session.scalars(select(DocumentFacility).where(
        DocumentFacility.document_id == document_id,
    )).all()
    # Countries the linked organizations are based in (the "grupuj po kraju" view of the organization chips).
    seats_by_organization: dict[int, list[dict]] = {}
    organization_ids = {link.organization_id for link in organization_links_by_entity.values()}
    if organization_ids:
        for seat in session.scalars(select(OrganizationCountry).where(
            OrganizationCountry.organization_id.in_(organization_ids),
            OrganizationCountry.relation == "based_in",
        ).order_by(OrganizationCountry.id)).all():
            seats_by_organization.setdefault(seat.organization_id, []).append(
                {"slug": seat.country_slug, "name_pl": slug_to_name(seat.country_slug) or seat.country_slug})

    from library.place_registry import name_key, profile_index

    place_profiles = profile_index(session)
    from library.geopolitics_service import name_key as event_name_key

    registry_events_by_key: dict[str, dict] = {}
    if any(r.entity_type == "eventName" for r in rows):
        from library.db.models import GeoEvent, GeoEventMentionLink

        for link, event in session.execute(
            select(GeoEventMentionLink, GeoEvent)
            .join(GeoEvent, GeoEvent.id == GeoEventMentionLink.event_id)
            .where(GeoEventMentionLink.document_id == document_id, GeoEventMentionLink.status == "confirmed")
        ).all():
            registry_events_by_key[link.name_key] = {
                "id": event.id, "title": event.title, "status": event.status, "surface": link.surface,
            }
    registry_concepts_by_key: dict[str, dict] = {}
    linked_concepts: dict = {}
    if any(r.entity_type == "conceptName" for r in rows):
        from library.concept_service import expansions_of
        from library.db.models import Concept, ConceptMentionLink

        for link, concept in session.execute(
            select(ConceptMentionLink, Concept)
            .join(Concept, Concept.id == ConceptMentionLink.concept_id)
            .where(ConceptMentionLink.document_id == document_id, ConceptMentionLink.status == "confirmed")
        ).all():
            linked_concepts[concept.id] = concept
            registry_concepts_by_key[link.name_key] = {
                "id": concept.id, "name": concept.name, "surface": link.surface, **expansions_of(concept),
            }
    from library.facility_service import BASE_TYPES

    bases_by_place = {}
    for link in facilities:
        if link.facility.facility_type in BASE_TYPES and link.place_entity_id is not None:
            bases_by_place.setdefault(link.place_entity_id, []).append({
                "kind": link.facility.facility_type, "count": link.mention_count,
            })

    place_types = {"geogName", "placeName"}
    place_names = [r.entity_text for r in rows if r.entity_type in place_types]
    pipelines_by_query: dict[str, InfraGeometry] = {}
    if place_names:
        infra_rows = (
            session.query(InfraGeometry)
            .filter(InfraGeometry.query.in_(place_names), InfraGeometry.resolved.is_(True))
            .all()
        )
        pipelines_by_query = {r.query: r for r in infra_rows}

    grouped: dict[str, list[dict]] = {
        "persName": [], "orgName": [], "geogName": [], "placeName": [], "facility": [], "eventName": [],
        "productName": [], "conceptName": [],
    }
    for row in rows:
        item: dict = {"id": row.id, "text": row.entity_text, "count": row.mention_count,
                      "variants": row.variants or [], "relevance": row.relevance or "central"}
        if row.entity_type in (*PLACE_TYPES, "orgName", "persName") and row.scoped_mentions:
            item["scoped_mentions"] = row.scoped_mentions
            item["count"] += len(row.scoped_mentions)
        if row.entity_type in {*place_types, "orgName"}:
            item["is_country"] = canonical_country_name(row.entity_text) is not None
        status = row.place_verification_status
        if row.entity_type in place_types:
            item["place_verification_status"] = status
            if row.id in bases_by_place:
                item["base_mentions"] = bases_by_place[row.id]
            place_profile = next((place_profiles[k] for k in (name_key(row.entity_text),
                                                              *(name_key(v) for v in (row.variants or [])))
                                  if k in place_profiles), None)
            if place_profile is not None and place_profile.wikipedia_url:
                item["wikipedia_url"] = place_profile.wikipedia_url
            item["place_review_reason"] = row.place_review_reason
            if not item["is_country"] and (split := suggest_place_split(row.entity_text, row.variants)):
                item["split_suggestion"] = split
            if status in ("needs_review", "rejected"):
                item["verified"] = False
        if row.geocode is not None:
            item["verified"] = row.geocode.resolved and status not in ("needs_review", "rejected")
            if status == "needs_review":
                item["proposed_geocode_id"] = row.geocode.id
                item["proposed_lat"] = float(row.geocode.lat) if row.geocode.lat is not None else None
                item["proposed_lon"] = float(row.geocode.lon) if row.geocode.lon is not None else None
                item["proposed_display_name"] = row.geocode.display_name
            elif item["verified"]:
                item["lat"] = float(row.geocode.lat) if row.geocode.lat is not None else None
                item["lon"] = float(row.geocode.lon) if row.geocode.lon is not None else None
                item["display_name"] = row.geocode.display_name
                historical = (row.geocode.raw or {}).get("historical") if row.geocode.osm_type == "historical_state" else None
                if historical:
                    item["historical"] = historical
        if row.entity_type in place_types and row.entity_text in pipelines_by_query:
            infra = pipelines_by_query[row.entity_text]
            item["place_kind"] = "pipeline"
            item["pipeline"] = {
                "kind": infra.kind,
                "substance": infra.substance,
                "name": infra.name,
                "geojson": infra.geojson,
            }
        if row.entity_type == "eventName":
            item["description"] = row.description
            # The registry event this name was linked to FOR THIS DOCUMENT (null = not linked yet), so the
            # chip can say so instead of looking unrelated to the registry entry.
            item["registry_event"] = next((
                registry_events_by_key[key]
                for key in (event_name_key(row.entity_text), *(event_name_key(v) for v in (row.variants or [])))
                if key in registry_events_by_key
            ), None)
        if row.entity_type == "conceptName":
            # The registry concept this name was linked to FOR THIS DOCUMENT (null = not linked yet).
            item["registry_concept"] = next((
                registry_concepts_by_key[key]
                for key in (event_name_key(row.entity_text), *(event_name_key(v) for v in (row.variants or [])))
                if key in registry_concepts_by_key
            ), None)
            if item["registry_concept"] is not None:
                _add_concept_spellings(session, document_id, item, linked_concepts[item["registry_concept"]["id"]])
            _add_hostile_actions(session, document_id, item)
        link = None
        if row.entity_type == "persName":
            # Exact mention first; otherwise another form of a person already linked to this document.
            link = persons_by_mention.get(row.entity_text) or person_link_for_mention(
                row.entity_text, row.variants, document_person_links)
        if link is not None:
            item["link_id"] = link["link_id"]
            item["person_id"] = link["person_id"]
            item["canonical_name"] = link["canonical_name"]
            item["person_description"] = link["description"]
            if excerpt := link.get("long_description_excerpt"):
                item["person_long_description_excerpt"] = excerpt
            item["wikidata_qid"] = link["wikidata_qid"]
            if link.get("wikipedia_url"):
                item["wikipedia_url"] = link["wikipedia_url"]
            item["confidence"] = link["confidence"]
        if row.entity_type == "orgName":
            source_link = next((
                sources_by_name.get(normalize_ner_text(name).casefold())
                for name in [row.entity_text, *(row.variants or [])]
                if sources_by_name.get(normalize_ner_text(name).casefold()) is not None
            ), None)
            if source_link is not None:
                item["information_source_id"] = source_link.source_id
                item["source_evidence"] = source_link.evidence_excerpt
                item["information_source_name"] = source_link.source.canonical_name
                item["information_source_type"] = source_link.source.source_type
                item["information_source_domain"] = source_link.source.domain
                item["information_source_description"] = source_link.source.description
                item["source_role"] = source_link.role
                item["source_attribution"] = source_link.attribution
                item["source_attribution_counts"] = source_link.attribution_counts or {}
                item["source_attribution_method"] = source_link.attribution_method
            organization_link = organization_links_by_entity.get(row.id)
            if organization_link is not None:
                item["organization_id"] = organization_link.organization_id
                item["organization_link_id"] = organization_link.id
                item["organization_review_status"] = organization_link.review_status
                item["organization_description"] = organization_link.organization.description
                item["organization_type"] = organization_link.organization.organization_type
                item["organization_countries"] = seats_by_organization.get(organization_link.organization_id, [])
                links = organization_link.organization.links or []
                item["organization_links"] = links
                wikipedia = organization_link.organization.wikipedia_url or _wikipedia_url_from_links(links)
                if wikipedia:
                    item["wikipedia_url"] = wikipedia
        grouped.setdefault(row.entity_type, []).append(item)
    for event in grouped["eventName"]:
        event_name = unidecode(event["text"]).casefold()
        related = [
            {"text": org["text"], **({"organization_id": org["organization_id"]}
                                   if "organization_id" in org else {})}
            for org in grouped["orgName"]
            if org["text"] and unidecode(org["text"]).casefold() in event_name
        ]
        if related:
            event["related_organizations"] = related
    places_by_id = {item["id"]: item for kind in place_types for item in grouped[kind]}
    for link in facilities:
        facility = link.facility
        place = places_by_id.get(link.place_entity_id)
        base_fields = {}
        if facility.facility_type in BASE_TYPES:
            if place is None or place.get("place_verification_status") == "rejected":
                continue
            base_fields = {
                "place_kind": facility.facility_type,
                "place_names": [place["text"], *place["variants"]],
            }
        grouped["facility"].append({
            **base_fields,
            "id": link.id,
            "relevance": "central",
            "text": facility.canonical_name,
            "count": link.mention_count,
            # Preserve the surface form from this document.  It lets chapter
            # filtering and the reader tooltip match inflected mentions such
            # as "elektrowni jądrowej Gravelines".
            "variants": list(dict.fromkeys([
                link.raw_mention, *(facility.aliases or []), facility.canonical_name,
            ])),
            "facility_type": facility.facility_type,
            "place_name": facility.place_name,
            "lat": float(facility.latitude) if facility.latitude is not None else None,
            "lon": float(facility.longitude) if facility.longitude is not None else None,
            "facility_description": facility.description,
            "operator_name": facility.operator_name,
            "source_url": facility.source_url,
            "wikidata_qid": facility.wikidata_qid,
            "confidence": link.confidence,
        })
    return grouped


_INFLECTION_TYPES = ("geogName", "placeName", "orgName")


def inflected_phrases(name: str, text: str) -> list[str]:
    """Inflected forms of a multi-word name found in ``text`` ("Stanach Zjednoczonych" for "Stany Zjednoczone").

    Every word of the name is reduced to a stem (its length minus a 3-letter ending, at least 4 letters) and
    the words must follow each other in the text. A form is returned as written, capitalised like the name.
    """
    words = name.split()
    if not 2 <= len(words) <= 4 or any(len(re.sub(r"\W", "", word)) < 4 for word in words):
        return []
    stems = [re.escape(word[:max(4, len(word) - 3)]) for word in words]
    pattern = re.compile(r"(?<!\w)" + r"\s+".join(f"{stem}\\w*" for stem in stems) + r"(?!\w)", re.IGNORECASE)
    return list(dict.fromkeys(
        match.group(0) for match in pattern.finditer(text)
        if all(w[0].isupper() == m[0].isupper() for w, m in zip(words, match.group(0).split(), strict=False))
    ))


_WORD_END = r"(?!\w)"


def _is_acronym(needle: str) -> bool:
    """Two or more capital letters, optionally with digits or hyphens (NATO, GRU, UNHCR)."""
    letters = [char for char in needle if char.isalpha()]
    return len(letters) >= 2 and all(char.isupper() for char in letters) and " " not in needle


def _add_concept_spellings(session, document_id: int, item: dict, concept) -> None:
    """Let a linked concept mark every name it has in the text, including the inflected expansions.

    Read-time only: a manual row keeps what the reader marked, and a concept registered (or given an expansion)
    after the mention was marked is still highlighted without re-running NER.
    """
    from library.concept_detection import concept_surfaces

    doc = session.get(Document, document_id)
    if doc is None:
        return
    surfaces, count = concept_surfaces(concept, document_ner_text(doc))
    known = {value.casefold() for value in (item["text"], *item["variants"])}
    for surface in surfaces:
        if surface.casefold() not in known:
            known.add(surface.casefold())
            item["variants"] = [*item["variants"], surface]
    item["count"] = max(item["count"], count)


def _add_hostile_actions(session, document_id: int, item: dict) -> None:
    """Who does it to whom, for a concept that is a hostile action ("rosyjskich ataków informacyjnych").

    Derived from the text on every read and never stored; a country is shown only when the sentence names it.
    """
    from library.hostile_action_mentions import detect_hostile_actions

    doc = session.get(Document, document_id)
    if doc is None:
        return
    spellings = {value.casefold() for value in (item["text"], *item["variants"])}
    found = [
        {"actors": action.actors, "targets": action.targets, "status": action.status, "quote": action.sentence}
        for action in detect_hostile_actions(document_ner_text(doc))
        if action.phrase.casefold() in spellings
    ]
    if found:
        item["hostile_actions"] = found


def filter_entities_to_text(grouped: dict[str, list[dict]], text: str) -> dict[str, list[dict]]:
    """Subset of get_document_entities() output actually mentioned in text.

    Chapter-scoped attribution: the expensive verification (geocoder, Wikidata,
    LLM) stays document-level; this only checks which of the already-verified
    entities appear in the given fragment. Stored surface variants match as
    complete tokens (Unicode-aware boundaries on both sides). Rows without
    stored variants (predating the variants column) retain the legacy
    word-start prefix fallback against entity_text until the next refresh.
    Matching is case-insensitive, except that a capitalized needle only matches
    a surface form that is also capitalized.

    Kept items get their "count" REPLACED with the local mention count — the
    reader chip "Putin ×50" in chapter scope used to show the whole-book count,
    misleading for a chapter with a single mention. They remain alphabetically
    sorted so the reader sidebar is easy to verify against an expected list.
    Original dicts are not mutated (document-level callers keep global counts).
    """
    from library.facility_service import BASE_TYPES, base_mentions

    filtered: dict[str, list[dict]] = {}
    for entity_type, items in grouped.items():
        kept = []
        for item in items:
            if item.get("place_kind") in BASE_TYPES and entity_type == "facility":
                forms = base_mentions(text, item["place_kind"], item["place_names"])
                if forms:
                    kept.append({**item, "count": len(forms), "chapter_variants": list(dict.fromkeys(forms))})
                continue
            variants = item.get("variants") or []
            # The canonical name is a needle too: a manual row can list only some forms ("Stany") and
            # would otherwise never match the full name; inflected multi-word forms are found by stem.
            raw_needles = [*variants, item["text"]]
            if entity_type in _INFLECTION_TYPES:
                raw_needles.extend(inflected_phrases(item["text"], text))
            needles_by_key: dict[str, str] = {}
            for raw_needle in raw_needles:
                needle = raw_needle.strip()
                if needle:
                    needles_by_key.setdefault(needle.casefold(), needle)
            # A name split by sense counts only its own quoted mentions, never every occurrence of the name.
            exclusive = any(m.get("exclusive") for m in item.get("scoped_mentions") or [])
            needles = [] if exclusive else sorted(needles_by_key.values(), key=len, reverse=True)
            if not needles and not exclusive:
                continue

            # An acronym ("NATO") is matched as a whole word, in capitals only: the legacy word-start prefix
            # fallback for rows without variants counted "Natomiast" as NATO (doc #11263: NATO x17, none real).
            alternatives = "|".join(
                f"(?P<v{i}>{re.escape(needle)}{_WORD_END if _is_acronym(needle) else ''})"
                for i, needle in enumerate(needles)
            )
            right_boundary = r"(?!\w)" if variants else ""
            pattern = re.compile(rf"(?<!\w)(?:{alternatives}){right_boundary}", re.IGNORECASE)

            matched_variant_indexes: set[int] = set()
            matched_spans = []
            local_count = 0
            for match in (pattern.finditer(text) if needles else ()):
                variant_index = int(match.lastgroup[1:])
                needle = needles[variant_index]
                matched_text = match.group(0)
                if needle[0].isupper() and not matched_text[0].isupper():
                    continue
                if _is_acronym(needle) and matched_text != needle:
                    continue
                matched_variant_indexes.add(variant_index)
                matched_spans.append(match.span())
                local_count += 1

            scoped_forms = []
            if entity_type in (*PLACE_TYPES, "orgName", "persName") and item.get("scoped_mentions"):
                from library.org_bare_heads import matched_scoped_forms

                scoped_forms = matched_scoped_forms(item["scoped_mentions"], text, matched_spans)
                local_count += len(scoped_forms)
            if local_count:
                chapter_variants = [
                    needle for i, needle in enumerate(needles) if i in matched_variant_indexes
                ]
                chapter_variants = list(dict.fromkeys([*chapter_variants, *scoped_forms]))
                local_bases = [
                    {**base, "count": len(base_mentions(text, base["kind"], [item["text"], *variants]))}
                    for base in item.get("base_mentions", [])
                ]
                local_item = {**item, "count": local_count, "chapter_variants": chapter_variants}
                if local_bases:
                    local_item["base_mentions"] = local_bases
                if "hostile_actions" in local_item:  # only the sentences of this fragment
                    local_item["hostile_actions"] = [a for a in local_item["hostile_actions"] if a["quote"] in text]
                kept.append(local_item)
        kept.sort(key=lambda i: i["text"])
        filtered[entity_type] = kept
    return filtered


PLACE_TYPES = ("geogName", "placeName")
_SPLIT_CONJUNCTIONS = {"i", "oraz", "a", "z", "and"}
_SPLIT_TOKEN = re.compile(r"[^\s,;/]+")


def split_place_tokens(text: str) -> list[str]:
    """Words of a place mention without list separators ("Pakistanem i Afganistanem" -> 2 tokens)."""
    return [t for t in _SPLIT_TOKEN.findall(text or "") if t.casefold() not in _SPLIT_CONJUNCTIONS and t != "-"]


def country_split_parts(form: str) -> list[tuple[str, str]] | None:
    """`(canonical country, its words as written)` for a mention that is only a list of countries.

    "Stanów Zjednoczonych Rosji" -> [("Stany Zjednoczone", "Stanów Zjednoczonych"), ("Rosja", "Rosji")].
    Greedy longest match, so a two-word country ("Korea Południowa") is never cut in half; every
    token must belong to a country and at least two distinct countries must come out, otherwise None.
    """
    from library.country_gazetteer import canonical_country_name

    tokens = split_place_tokens(form)
    if len(tokens) < 2:
        return None
    parts: list[tuple[str, str]] = []
    index = 0
    while index < len(tokens):
        for end in range(len(tokens), index, -1):
            surface = " ".join(tokens[index:end])
            name = canonical_country_name(surface)
            if name is not None:
                parts.append((name, surface))
                index = end
                break
        else:
            return None
    return parts if len({name for name, _surface in parts}) >= 2 else None


def _split_country_lists(groups: dict[tuple[str, str], dict]) -> list[str]:
    """Replace a mention that is only a list of countries by one group per country.

    spaCy reads "przywódców Stanów Zjednoczonych Rosji" (a missing comma in a transcript) as one
    organization or place. Every word of it belongs to a country, so the split is deterministic: the
    glued group disappears, its mentions are added to each country's `placeName` group (created when
    the document has none) and the words as written become that country's surface forms, so the chip
    still highlights them. Returns the names of the groups that were split.
    """
    split: list[str] = []
    for key in [key for key in groups if key[0] in {"orgName", "placeName", "geogName"}]:
        parts = country_split_parts(key[1])
        if parts is None:
            continue
        group = groups.pop(key)
        names = [name for name, _surface in parts]
        surfaces: dict[str, list[str]] = {name: [] for name in names}
        for name, surface in parts:
            surfaces[name].append(surface)
        for form in group.get("variants", []):
            other = country_split_parts(form)
            if other is not None and [name for name, _surface in other] == names:
                for name, surface in other:
                    surfaces[name].append(surface)
        for name in dict.fromkeys(names):
            target_key = next(
                (k for k in groups if k[0] in {"placeName", "geogName"} and k[1].casefold() == name.casefold()),
                None,
            )
            if target_key is None:
                target_key = ("placeName", name)
                groups[target_key] = {"count": 0, "variants": [], "raw_lemmas": [name]}
            target = groups[target_key]
            target["count"] += group["count"]
            for surface in surfaces[name]:
                if surface not in target["variants"]:
                    target["variants"].append(surface)
        split.append(key[1])
    return split


def suggest_place_split(text: str, variants: list[str] | None = None) -> list[str] | None:
    """Canonical country names when a place mention is only a list of countries.

    "Pakistanem Afganistanem" -> ["Pakistan", "Afganistan"]. Greedy longest match so a
    two-word country ("Korea Południowa") is never cut in half; every token must belong
    to a country and at least two distinct countries must come out, otherwise None.
    Only a suggestion: the reviewer confirms (and may edit) the parts.
    """
    for form in [text, *(variants or [])]:
        parts = country_split_parts(form)
        if parts:
            return list(dict.fromkeys(name for name, _surface in parts))
    return None


# orgName is accepted as a merge *source* (not target) to cover NER
# misclassifications where the same real-world place was tagged orgName in
# one mention and geogName/placeName in another within the same document
# (e.g. "Kijów" — see docs discussion, no dedicated doc file yet).
MERGEABLE_PLACE_SOURCE_TYPES = (*PLACE_TYPES, "orgName")


def clear_entity_prompt_provenance(row) -> None:
    """Keep the displayed mention evidence when a human takes over its attribution."""
    if getattr(row, "prompt_evidence", None):
        row.prompt_evidence = None
    if any("prompt_version" in mention for mention in (getattr(row, "scoped_mentions", None) or [])):
        row.scoped_mentions = [{key: value for key, value in mention.items() if key != "prompt_version"}
                               for mention in row.scoped_mentions]


def merge_document_entities(
    source: DocumentEntity, target: DocumentEntity, *, target_source: str = "manual", add_count: bool = True,
) -> None:
    """Fold source into target: sum mention_count, union variants, adopt a
    missing geocode_id from source. Caller deletes source from the session and
    owns the transaction/validation (document/type checks) — see
    POST /document/<id>/places/merge in server.py. Unlike orgName merges,
    places have no cross-document registry, so this is per-document only.
    Marks target as source=target_source (default 'manual') so
    refresh_document_entities() never overwrites this merge on the next NER
    run for a human-made merge. Automatic callers (place_verification.py's
    geocoder-driven canonicalization, Faza 3) pass target_source='geocoded'
    instead — that merge is cheap to redo on every place-verification pass,
    so it deliberately does NOT get the same refresh-survival protection as
    a human decision.
    """
    combined_variants = dict.fromkeys(target.variants or [])
    for value in [source.entity_text, *(source.variants or [])]:
        if value.casefold() != target.entity_text.casefold():
            combined_variants.setdefault(value)
    target.variants = list(combined_variants)
    if target.entity_type in (*PLACE_TYPES, "persName"):
        # Preserve occurrences, including repeated identical quotes, but do not
        # duplicate evidence when replaying a merge onto a surviving manual row.
        mentions = list(target.scoped_mentions or [])
        seen = Counter((m["form"], m["quote"]) for m in mentions)
        source_mentions = source.scoped_mentions if source.entity_type in (*PLACE_TYPES, "persName") else []
        for mention in source_mentions or []:
            key = (mention["form"], mention["quote"])
            if seen[key]:
                seen[key] -= 1
            else:
                mentions.append(mention)
        target.scoped_mentions = mentions or None
    else:
        # Organization evidence needs reclassification, except the only record of a split capital name.
        target.scoped_mentions = [m for row in (target, source) for m in (row.scoped_mentions or [])
                                  if m.get("exclusive")] or None
    if add_count:  # False when replaying onto a manual row that already carries this count
        target.mention_count += source.mention_count
    if target.geocode_id is None and source.geocode_id is not None:
        target.geocode_id = source.geocode_id
    target.source = target_source
    if target_source == "manual":
        clear_entity_prompt_provenance(target)
    else:
        target.prompt_evidence = [
            *(getattr(target, "prompt_evidence", None) or []), *(getattr(source, "prompt_evidence", None) or []),
        ] or None
