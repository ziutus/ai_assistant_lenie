"""Verify NER place candidates and tag documents with miejsce-* (NER stage 3).

Pipeline per docs/ner-integration-plan.md and docs/adr/adr-018-geo-place-ner-locationiq.md:
NER candidates (document_entities, geogName/placeName) → geocoder confirms the
place exists (LocationIQ + match-quality check, cached in geocode_cache) →
LLM confirms the mentions are actually about that place, not a homonymous
non-geographic proper noun (library/place_context_classifier.py — e.g.
"Wisła" as the air-defense system "Wisła-Narew-Pilica", not the river) → LLM
confirms which of the survivors the article actually discusses → tags
`miejsce-<slug>` merged into doc.tags (accumulating, like country tags).

Tags are built from the geocoder's canonical spelling (canonical_place_name on
display_name), not the NER surface form: spaCy doesn't always lemmatize proper
names, so "Kijów" and "Kijowa" arrive as separate entities — slugging the
surface form used to produce duplicate tags (miejsce-kijow + miejsce-kijowa).
Entities sharing a canonical name are grouped, and their mention counts merged,
before the context check, the AUTO_CONFIRM_MENTIONS threshold and the LLM
relevance check.

Countries are skipped entirely — they already have the kraj-* pipeline
(country_gazetteer + extract_countries_hybrid) and the map highlights them
from those tags; geocoding them here would only burn API quota.

Only completed geocode results (including clean misses) are cached. Temporary
failures leave entities unchanged and are retried on the next refresh.

When a geocode has no plausible match, `_retry_after_stripping_country()` checks whether it
failed because NER merged the place with an adjacent country mention across
missing punctuation (country_gazetteer.strip_country_edge — doc #9394's
"Al-Faszirze Emiraty"). If so, the country is split off and the remaining
place name retried on its own, canonicalized first the same way a clean
mention would be. For a remaining miss, a high-confidence context verdict can
supply an inflection recovery anchored in a literal NER surface. The normal
geocode check must confirm the proposed name before merging or tagging it.

Known geopolitical macro-regions ("Sahel", "Bliski Wschód" — see
geopolitical_region_gazetteer.py) never reach the live geocoder at all:
`_get_or_create_geocode()` synthesizes an approximate, always-resolved
GeocodeCache row for them instead, since a live LocationIQ query for these
names is unreliable by construction (doc #9394's "Sahel" investigation).

Historical states ("Jugosławia", "ZSRR" - historical_state_gazetteer.py) get the
same treatment, additionally flagged `historical` (period + successors in
`GeocodeCache.raw`) so the UI shows them as historical, not as a normal
geocoder-confirmed place.

A name that never resolves at all (the geocoder has nothing plausible to
offer) is also run past place_context_classifier.py, which now recognizes a
third outcome besides place/not_place: a government-seat building name used
metonymically for the institution housed there ("Biały Dom ogłosił...", "Na
Kremlu rozumieją, że..." — docs #9394/#9345). These mentions permanently fail
to geocode (LocationIQ's best match for a bare "Biały Dom" is an unrelated
Moscow office building) yet aren't nonsense either — `_reclassify_as_
organization()` retypes them to orgName and resolves them through
library/organization_registry.py instead of leaving them stuck as an
unverified place forever.
"""

import logging
import re

from unidecode import unidecode

from library.capital_metonymy import CAPITALS
from library.db.models import DocumentEntity, DocumentOrganization, GeocodeCache
from library.geocode_aliases import geocode_alias, geocode_country_hint
from library.generic_place_names import match_generic_place_name
from library.geopolitical_region_gazetteer import geopolitical_region_centroid
from library.historical_state_gazetteer import historical_state
from library.locationiq_client import GeocodeUnavailable, canonical_place_name, geocode, is_plausible_match

logger = logging.getLogger(__name__)

PLACE_ENTITY_TYPES = ("geogName", "placeName")

# A place mentioned this many times is clearly discussed — no LLM needed.
# The LLM relevance check exists to filter out passing mentions, and mention
# count is a direct signal of that.
AUTO_CONFIRM_MENTIONS = 3
MAX_CONTEXT_GEOCODE_RETRIES = 8


def _slugify(name: str) -> str:
    """"Cieśnina Ormuz" -> "ciesnina-ormuz" (same convention as kraj-* slugs)."""
    ascii_name = unidecode(name).lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")


def _is_country(name: str) -> bool:
    """Whether `name` IS (whole-string) a country, not merely a place whose name
    happens to contain one as a substring ("Port Sudan", "Al-Faszirze Emiraty").
    detect_countries() is a deliberately over-matching candidate generator
    (used e.g. by article_tagging.extract_countries_hybrid()'s LLM-filtered
    prescreen) — wrong here, since it silently dropped "Port Sudan" and
    similar compound place names out of the geocoding candidate list entirely.
    canonical_country_name() requires the full normalized string to match.
    """
    from library.country_gazetteer import canonical_country_name
    return canonical_country_name(name) is not None


def _relabel_alias_hit(canonical_query: str, hit: dict) -> dict:
    """Swap the alias-language leading segment of display_name for the
    original (Polish) query before it's cached/used for canonicalization.

    display_name is hierarchical ("El Fasher, Sudan Zachodni, Sudan") — its
    first part names the place itself. Left as-is, canonical_place_name()
    would pick that English segment as the "canonical spelling" and rename
    the entity/tag to it (undoing city_gazetteer.py's Polish canonicalization
    and colliding with the Al-Faszir NerCorrection rule). Coordinates/class/
    importance stay from the real hit — only the label changes.
    """
    display_name = hit.get("display_name") or ""
    _, _, rest = display_name.partition(",")
    relabeled = f"{canonical_query},{rest}" if rest else canonical_query
    return {**hit, "display_name": relabeled}


def resolve_geocode(query: str) -> dict:
    """Resolve query, alias and country hint into cache fields, or raise GeocodeUnavailable.

    Shared by cache creation and in-place repair; performs no database writes.
    """
    hit = geocode(query, raise_on_failure=True)
    resolved = hit is not None and is_plausible_match(query, hit)
    if not resolved:
        alias = geocode_alias(query)
        if alias is not None:
            alias_hit = geocode(alias, raise_on_failure=True)
            if alias_hit is not None and is_plausible_match(alias, alias_hit):
                hit, resolved = _relabel_alias_hit(query, alias_hit), True
    if not resolved:
        country_code = geocode_country_hint(query)
        if country_code is not None:
            hint_hit = geocode(query, countrycodes=country_code, raise_on_failure=True)
            if hint_hit is not None and is_plausible_match(query, hint_hit):
                hit, resolved = hint_hit, True
    if resolved:
        canonical = canonical_place_name(query, hit.get("display_name") or "")
        if canonical.casefold() != query.casefold():
            # An inflected query can resolve to a minor namesake. Try its
            # canonical spelling once, without recursively resolving it.
            canonical_hit = geocode(canonical, raise_on_failure=True)
            if (canonical_hit is not None and is_plausible_match(canonical, canonical_hit)
                    and hit.get("importance") is not None and canonical_hit.get("importance") is not None
                    and float(canonical_hit["importance"]) >= float(hit["importance"]) + 0.2):
                if canonical_place_name(query, canonical_hit.get("display_name") or "") != canonical:
                    canonical_hit = _relabel_alias_hit(canonical, canonical_hit)
                hit = canonical_hit
    return dict(
        resolved=resolved,
        display_name=hit.get("display_name") if hit else None,
        lat=hit.get("lat") if hit else None,
        lon=hit.get("lon") if hit else None,
        osm_class=hit.get("class") if hit else None,
        osm_type=hit.get("type") if hit else None,
        importance=hit.get("importance") if hit else None,
        raw=hit,
    )


def _get_or_create_geocode(session, query: str) -> GeocodeCache | None:
    """Cache completed geocoding results; return None without writing on failure.

    When the Polish query's hit fails the match-quality check, retry once
    through geocode_aliases.geocode_alias() — the English/OSM transliteration
    for a small, known set of places LocationIQ can't find under their Polish
    spelling. The alias is only ever used to find the right coordinates; the
    cached row stays keyed by `query` (the original, NER-canonicalized name)
    with its display_name relabeled back to that name (_relabel_alias_hit),
    so tags/display spelling and future lookups are unaffected by the alias.

    If that still fails (or no alias is registered), retry once more with
    geocode_aliases.geocode_country_hint() — a country-code bias for names
    whose spelling is already right but whose bare query loses LocationIQ's
    ranking to an unrelated place elsewhere (doc #9394: "Kosti" ranks a
    Czech castle over the Sudanese city). The query text itself is unchanged,
    so no relabeling is needed and is_plausible_match() keeps comparing the
    original short query.
    """
    historical = historical_state(query)
    if historical is not None:
        # Historical state (Jugosławia, ZSRR...) - no geocoder knows a state
        # that no longer exists. Synthesize a resolved row and keep the period
        # in `raw` so the API can flag the place as historical.
        row = session.query(GeocodeCache).filter(GeocodeCache.query == query).one_or_none()
        if row is None:
            row = GeocodeCache(query=query)
            session.add(row)
        row.resolved = True
        row.display_name = query
        row.lat = historical.lat
        row.lon = historical.lon
        row.osm_class = "boundary"
        row.osm_type = "historical_state"
        row.importance = None
        row.raw = {"historical": historical.info()}
        session.flush()
        return row

    centroid = geopolitical_region_centroid(query)
    if centroid is not None:
        # Known geopolitical macro-region (Sahel, Bliski Wschód...) — never
        # query LocationIQ at all, see geopolitical_region_gazetteer.py's
        # module docstring for why a live query can't be trusted here.
        lat, lon = centroid
        row = session.query(GeocodeCache).filter(GeocodeCache.query == query).one_or_none()
        if row is None:
            row = GeocodeCache(query=query)
            session.add(row)
        # A negative cache entry may predate the curated macro-region
        # fallback.  The centroid is authoritative, so upgrade that entry
        # instead of preserving a historical LocationIQ miss forever.
        row.resolved = True
        row.display_name = query
        row.lat = lat
        row.lon = lon
        row.osm_class = "place"
        row.osm_type = "region"
        row.importance = None
        row.raw = None
        session.flush()
        return row

    row = session.query(GeocodeCache).filter(GeocodeCache.query == query).one_or_none()
    if row is not None:
        return row

    try:
        fields = resolve_geocode(query)
    except GeocodeUnavailable:
        logger.warning("Geocoder unavailable for %r; leaving cache unchanged", query)
        return None
    row = GeocodeCache(query=query, **fields)
    session.add(row)
    session.flush()  # assign id so entities can reference it
    return row


def _retry_after_stripping_country(session, entity_text: str) -> tuple[str, GeocodeCache] | None:
    """Recover a place entity whose NER span merged with an adjacent country
    mention (country_gazetteer.strip_country_edge — doc #9394's "Al-Faszirze
    Emiraty" from a missing comma between two clauses). Splits the country
    off, canonicalizes the remainder the same way a clean single-place
    mention would be (city/geo-feature gazetteers fix the inflected case a
    merged span never goes through), and retries geocoding it.

    Returns (canonical_remainder, resolved GeocodeCache row), or None if no
    country edge is found or the remainder still doesn't geocode.
    """
    from library.city_gazetteer import canonical_city_name
    from library.country_gazetteer import strip_country_edge
    from library.geo_feature_gazetteer import canonical_geo_feature_name
    from library.region_gazetteer import canonical_region_name

    stripped = strip_country_edge(entity_text)
    if stripped is None:
        return None
    remainder, _country = stripped
    canonical_remainder = (
        canonical_geo_feature_name(remainder)
        or canonical_city_name(remainder)
        or canonical_region_name(remainder)
        or remainder
    )
    row = _get_or_create_geocode(session, canonical_remainder)
    if row is None or not row.resolved:
        return None
    return canonical_remainder, row


def place_needs_review(entity: DocumentEntity) -> bool:
    """Keep generic names blocked independently of geocoder/LLM confidence."""
    if entity.place_verification_status in ("needs_review", "rejected"):
        return True
    if entity.place_verification_status == "confirmed" or entity.source == "manual":
        return False
    canonical = None
    if entity.geocode is not None:
        canonical = canonical_place_name(entity.entity_text, entity.geocode.display_name or "")
    rule = match_generic_place_name(entity.entity_text, entity.variants, canonical)
    if rule is not None:
        entity.place_verification_status = "needs_review"
        entity.place_review_reason = rule.id
    return rule is not None


def add_place_tag(doc, entity: DocumentEntity) -> str | None:
    """Shared last gate before writing a place tag; never changes the cache."""
    if entity.relevance == "figurative":
        return None
    if place_needs_review(entity) or entity.geocode is None or not entity.geocode.resolved:
        return None
    canonical = canonical_place_name(entity.entity_text, entity.geocode.display_name or "")
    tag = f"miejsce-{_slugify(canonical)}"
    if doc is not None:
        tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
        if tag not in tags:
            doc.tags = ",".join([*tags, tag])
    return tag


def geocode_single_place(session, doc, entity: DocumentEntity, selected_geocode=None) -> dict:
    """Geocode a manually confirmed place without changing its name or running LLMs."""
    result = {"geocoded": False, "same_place_entity": None}
    if selected_geocode is not None:
        row = selected_geocode
    else:
        try:
            with session.begin_nested():
                row = _get_or_create_geocode(session, entity.entity_text)
                if row is None:
                    return result
                if not row.resolved:
                    retry = _retry_after_stripping_country(session, entity.entity_text)
                    if retry is not None:
                        _, row = retry
        except Exception:
            logger.exception("Single-place geocoding failed for entity %s", entity.id)
            return result
    if row is None or not row.resolved:
        return result

    entity.geocode = row
    entity.geocode_id = row.id
    canonical = canonical_place_name(entity.entity_text, row.display_name or "")
    add_place_tag(doc, entity)
    result["geocoded"] = True
    others = session.query(DocumentEntity).filter(
        DocumentEntity.document_id == entity.document_id,
        DocumentEntity.entity_type.in_(PLACE_ENTITY_TYPES),
        DocumentEntity.id != entity.id,
    ).all()
    for other in others:
        if other.geocode is not None and other.geocode.resolved and (
            other.geocode_id == row.id
            or canonical_place_name(other.entity_text, other.geocode.display_name or "") == canonical
        ):
            result["same_place_entity"] = {
                "id": other.id, "text": other.entity_text, "entity_type": other.entity_type,
            }
            break
    return result


def remove_orphaned_tag(session, document, deleted_entity: DocumentEntity) -> str | None:
    """Drop a miejsce-* tag after its last supporting entity is deleted.

    verify_document_places() writes tags once, independent of document_entities
    — deleting the entity row (DELETE /website_entities/<id>) used to leave a
    stale tag behind (e.g. "Pilica" deleted from doc 9267 but miejsce-pilica
    stayed in doc.tags). Call this before the caller commits the entity
    deletion. Returns the removed tag, or None if nothing changed (entity
    wasn't a resolved place, its tag wasn't present, or another entity of this
    document still maps to the same canonical place/tag).
    """
    if deleted_entity.entity_type not in PLACE_ENTITY_TYPES:
        return None
    if deleted_entity.geocode is None or not deleted_entity.geocode.resolved:
        return None
    canonical = canonical_place_name(deleted_entity.entity_text, deleted_entity.geocode.display_name or "")
    tag = f"miejsce-{_slugify(canonical)}"
    existing = [t.strip() for t in (document.tags or "").split(",") if t.strip()]
    if tag not in existing:
        return None

    remaining = (
        session.query(DocumentEntity)
        .filter(
            DocumentEntity.document_id == document.id,
            DocumentEntity.entity_type.in_(PLACE_ENTITY_TYPES),
            DocumentEntity.id != deleted_entity.id,
            DocumentEntity.geocode_id.isnot(None),
        )
        .all()
    )
    for ent in remaining:
        if (ent.relevance != "figurative" and not place_needs_review(ent)
                and ent.geocode is not None and ent.geocode.resolved):
            other_canonical = canonical_place_name(ent.entity_text, ent.geocode.display_name or "")
            if f"miejsce-{_slugify(other_canonical)}" == tag:
                return None

    document.tags = ",".join(t for t in existing if t != tag)
    return tag


def _supported_place_slugs(entities) -> set[str]:
    """Slugs of the miejsce-* tags the given LIVE place entities justify.

    A tag is supported by the entity's own name or, once resolved, by the geocoder's canonical spelling —
    the two forms verify_document_places()/add_place_tag() write. Surface variants never support a tag
    ("Manili" next to "Manila" must not keep miejsce-manili alive). Figurative, rejected and held-for-review
    places justify nothing, exactly as they never get a tag in the first place.
    """
    slugs: set[str] = set()
    for ent in entities:
        if ent.entity_type not in PLACE_ENTITY_TYPES or ent.relevance == "figurative":
            continue
        if ent.place_verification_status in ("needs_review", "rejected"):
            continue
        slugs.add(_slugify(ent.entity_text or ""))
        geo = ent.geocode
        if geo is not None and geo.resolved:
            slugs.add(_slugify(canonical_place_name(ent.entity_text, geo.display_name or "")))
    slugs.discard("")
    return slugs


def prune_unsupported_place_tags(doc, entities) -> list[str]:
    """Drop miejsce-* tags that no live place entity of the document justifies; returns the removed tags.

    NER refresh rebuilds the entity rows and verify_document_places() only ADDS tags, so a tag written for a
    name that no longer exists ("Manili" after the text was corrected to "Manila", doc #11263) stayed forever.
    miejsce-* tags are derived data — reopen_editing() already clears all of them — so this keeps them in step.
    Nothing is pruned for a document without place entities (an empty extraction must not wipe the tags).
    """
    if not entities:
        return []
    tags = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
    supported = _supported_place_slugs(entities)
    stale = [t for t in tags if t.startswith("miejsce-") and t[len("miejsce-"):] not in supported]
    if stale:
        doc.tags = ",".join(t for t in tags if t not in stale)
    return stale


def _set_place_context_evidence(entity: DocumentEntity, result: dict) -> None:
    from library.place_context_classifier import TASK

    evidence = [item for item in (getattr(entity, "prompt_evidence", None) or [])
                if not item["prompt_version"].startswith(f"{TASK}-")]
    if version := result.get("prompt_version"):
        evidence.append({"prompt_version": version, "verdict": result["predicted_class"],
                         "entity_text": result["entity_text"]})
    entity.prompt_evidence = evidence or None


def _reclassify_as_organization(session, doc, ent: DocumentEntity, text: str = "") -> None:
    """Retype a place entity used metonymically for the institution housed
    there (doc #9345's "Na Kremlu rozumieją, że..." — Russia's leadership,
    not the building; doc #9394's "Biały Dom" in a different sentence would
    read the same way) into orgName and resolve it through the same global
    registry ordinary orgName entities go through (library/organization_
    registry.py), instead of leaving it stuck as a place that permanently
    fails to geocode (LocationIQ's best match for a bare "Biały Dom" is an
    unrelated Moscow office building, not the White House — see
    place_context_classifier.py's module docstring).

    entity_text may already exist as a separate orgName row for this
    document (spaCy tagged one mention geogName and another orgName in the
    same article) — merge into it instead of retyping in place, which would
    violate document_entities' (document_id, entity_type, entity_text)
    unique constraint.
    """
    from library.entity_service import merge_document_entities
    from library.org_nominative import propose_nominative
    from library.organization_registry import resolve_or_create

    existing_org_row = (
        session.query(DocumentEntity)
        .filter(
            DocumentEntity.document_id == doc.id,
            DocumentEntity.entity_type == "orgName",
            DocumentEntity.entity_text == ent.entity_text,
        )
        .one_or_none()
    )
    if existing_org_row is not None:
        merge_document_entities(ent, existing_org_row, target_source=existing_org_row.source)
        session.delete(ent)
        return

    evidence: dict = {}
    organization, confidence = resolve_or_create(
        session, ent.entity_text, ent.variants or [],
        nominative=lambda name: propose_nominative(
            name, text, doc.title or "", document_id=doc.id, evidence=evidence,
        ),
    )
    if evidence:
        ent.prompt_evidence = [*(ent.prompt_evidence or []), {**evidence, "organization_id": organization.id}]
    # The registry may map this spelling onto an organization the document is
    # already linked to under another spelling ("MSZU" place vs "mSZU" orgName,
    # doc #11137); a second link would violate (document_id, organization_id).
    existing_link = (
        session.query(DocumentOrganization)
        .filter(
            DocumentOrganization.document_id == doc.id,
            DocumentOrganization.organization_id == organization.id,
        )
        .one_or_none()
    )
    if existing_link is not None:
        linked_row = (
            session.get(DocumentEntity, existing_link.document_entity_id)
            if existing_link.document_entity_id is not None else None
        )
        if linked_row is not None:
            merge_document_entities(ent, linked_row, target_source=linked_row.source)
        session.delete(ent)
        return

    # Like every other orgName row, a multiword one carries the registry name ("Białym Domu" -> "Biały Dom").
    surface, name = ent.entity_text, organization.canonical_name
    if len(surface.split()) >= 2 and name != surface:
        named_row = (
            session.query(DocumentEntity)
            .filter(
                DocumentEntity.document_id == doc.id,
                DocumentEntity.entity_type == "orgName",
                DocumentEntity.entity_text == name,
            )
            .one_or_none()
        )
        if named_row is None:
            ent.entity_text = name
            ent.variants = [value for value in dict.fromkeys([surface, *(ent.variants or [])]) if value != name]
        else:
            merge_document_entities(ent, named_row, target_source=named_row.source)
            session.delete(ent)
            session.add(DocumentOrganization(
                document_id=doc.id, organization_id=organization.id,
                document_entity_id=named_row.id, confidence=confidence,
            ))
            return

    ent.entity_type = "orgName"
    ent.geocode = None
    ent.geocode_id = None
    session.add(DocumentOrganization(
        document_id=doc.id,
        organization_id=organization.id,
        document_entity_id=ent.id,
        confidence=confidence,
    ))


def _canonicalize_and_merge_places(
    session, candidates: list[DocumentEntity], existing: list[DocumentEntity] | tuple = (),
) -> list[DocumentEntity]:
    """Rename entity_text to the geocoder's canonical spelling and physically
    merge document_entities rows that converge on the same canonical place
    (Faza 3 of docs/ner-multiword-place-display-names, see tmp/ plan).

    This is the same canonical_place_name() grouping verify_document_places()
    already computes for tags (module docstring) — extended to also fix what
    the reader/entities panel actually shows, not just doc.tags. Handles the
    cases text-only normalization (ner_client.py's nominative-surface
    preference) cannot: no nominative form anywhere in the text at all (e.g.
    "Zatoki Perskiej" with every mention genitive), a single unlemmatized
    one-word mention ("Gazę"), and two entities whose lemma diverged enough
    that ner_client.py's grouping never saw them as the same name at all
    ("Port Sudan" vs "Port Sudanem" — inconsistent per-token lemmatization).

    Returns the surviving entity list (deleted rows replaced by their merge
    target) so the caller's subsequent tag-building pass sees live rows.
    """
    from library.entity_service import merge_document_entities

    by_canonical: dict[str, list[DocumentEntity]] = {}
    unresolved: list[DocumentEntity] = []
    for ent in candidates:
        if place_needs_review(ent):
            unresolved.append(ent)
            continue
        if ent.geocode is None or not ent.geocode.resolved:
            unresolved.append(ent)
            continue
        canonical = canonical_place_name(ent.entity_text, ent.geocode.display_name or "")
        by_canonical.setdefault(canonical, []).append(ent)

    # One geocoder answer without Polish letters ("Kijow, Ukraina") keeps "Kijów" for a row spelled so but
    # gives "Kijow" for "Kijowa": the same answer under both spellings is one place.
    for plain in [name for name in by_canonical if name.isascii()]:
        answers = {row.geocode.display_name for row in by_canonical[plain]}
        accented = next((
            name for name, rows in by_canonical.items()
            if not name.isascii() and unidecode(name).lower() == plain.lower()
            and answers & {row.geocode.display_name for row in rows}
        ), None)
        if accented is not None:
            by_canonical[accented].extend(by_canonical.pop(plain))

    survivors: list[DocumentEntity] = list(unresolved)
    deleted = set()
    renames = []
    for canonical, rows in by_canonical.items():
        rows = [row for row in rows if row not in deleted]
        if not rows:
            continue
        # A row already spelled exactly like the canonical form is most
        # likely the one ner_client.py's Faza 1 nominative-preference
        # already got right from the text alone — anchor the merge on it
        # instead of picking by mention count, so a correct text-only result
        # is never silently overwritten by a differently-spelled duplicate.
        target = next((row for row in rows if row.entity_text == canonical), None)
        if target is None:
            target = max(rows, key=lambda row: (row.mention_count or 0) + len(row.scoped_mentions or []))
        for row in rows:
            if row is target:
                continue
            merge_document_entities(row, target, target_source="geocoded")
            session.delete(row)
            deleted.add(row)
        if target.entity_text != canonical:
            # Include candidates in other groups, and defer renames so their occupied names
            # remain visible regardless of group order (doc #11278: Kijowa / Kijów).
            clash = next((other for other in (*existing, *candidates)
                          if other not in rows and other not in deleted
                          and other.document_id == target.document_id and other.entity_type == target.entity_type
                          and other.entity_text == canonical), None)
            if clash is not None:
                geocode_before = clash.geocode_id
                merge_document_entities(target, clash, target_source=clash.source or "ner")
                clash.geocode_id = geocode_before  # a country keeps no place geocode
                session.delete(target)
                deleted.add(target)
                continue
            renames.append((target, canonical))
        survivors.append(target)
    if by_canonical:
        # Release deleted rows' unique keys before issuing any UPDATEs.
        session.flush()
        for target, canonical in renames:
            if target not in deleted:
                target.entity_text = canonical
                target.source = "geocoded"
        session.flush()
    return [row for row in survivors if row not in deleted]


def _context_geocode_query(result: dict, entity: DocumentEntity) -> str | None:
    """Accept an inflection recovery anchored in a literal NER surface."""
    if (result["predicted_class"] != "place" or result["confidence"] != "high"
            or entity.place_verification_status is not None or entity.entity_type not in PLACE_ENTITY_TYPES):
        return None
    proposal = result.get("full_name", "")
    if not 4 <= len(proposal) <= 80 or not all(word.isalpha() for word in proposal.split()):
        return None
    if _is_country(proposal):
        return None
    base = unidecode(proposal).casefold()
    surface = unidecode(result["entity_text"]).casefold()
    if not (base != unidecode(entity.entity_text).casefold()
            and 0 < len(surface) - len(base) <= 4 and surface.startswith(base)):
        return None
    return proposal


def verify_document_places(session, doc, text: str, progress_callback=None) -> dict:
    """Geocode the document's place entities, canonicalize/merge duplicates
    and tag confirmed places.

    Queues all changes on the session without committing (caller owns the
    transaction). Returns a summary: {"checked": int, "resolved": [names],
    "tagged": [tags]}. Countries and already-linked entities are skipped, so
    repeat runs only pay for new names.
    """
    from library.llm_usage.context import document_usage_context

    with document_usage_context(doc.id):
        entities = (
            session.query(DocumentEntity)
            .filter(
                DocumentEntity.document_id == doc.id,
                DocumentEntity.entity_type.in_(PLACE_ENTITY_TYPES),
            )
            .all()
        )

        checked = 0
        resolved_names: list[str] = []
        # Human corrections/merges must survive enrichment as well as NER refresh:
        # canonicalization and context classification can otherwise rename/retype them.
        for ent in entities:
            if ent.relevance == "figurative":
                remove_orphaned_tag(session, doc, ent)
                continue
            if ent.place_verification_status == "confirmed":
                add_place_tag(doc, ent)
            elif ent.place_verification_status == "rejected":
                # Rejected earlier (context verdict, "not a place"): a tag an older run wrote must not stay.
                remove_orphaned_tag(session, doc, ent)
        candidates = [ent for ent in entities if ent.source != "manual" and ent.relevance != "figurative"
                      and ent.place_verification_status != "confirmed" and not _is_country(ent.entity_text)]
        unavailable_ids = set()
        for index, ent in enumerate(candidates, start=1):
            place_needs_review(ent)
            if progress_callback is not None:
                progress_callback(index, len(candidates))
            resolved_name = ent.entity_text
            if ent.geocode_id is None:
                row = _get_or_create_geocode(session, ent.entity_text)
                if row is None:
                    checked += 1
                    unavailable_ids.add(id(ent))
                    continue
                ent.geocode = row
                if not ent.geocode.resolved:
                    fixed = _retry_after_stripping_country(session, ent.entity_text)
                    if fixed is not None:
                        # Do not rename the row here.  A clean mention of the
                        # recovered place may already be present in this document
                        # (doc #9394 has both "Al-Faszir" and the broken
                        # "Al-Faszirze Emiraty").  Renaming before
                        # _canonicalize_and_merge_places() gets a query-triggered
                        # autoflush and violates the unique document/type/text
                        # constraint before that later phase can merge the rows.
                        # The resolved geocode carries the canonical display name;
                        # canonicalization below will merge and rename safely.
                        resolved_name, ent.geocode = fixed
                checked += 1
            if ent.geocode is not None and ent.geocode.resolved:
                resolved_names.append(resolved_name)

        candidates = [ent for ent in candidates if id(ent) not in unavailable_ids]
        from functools import cache, partial

        from library.place_context_classifier import TASK, classify_place_context_candidates
        from library.prompt_templates import load_active_prompt

        get_template = cache(partial(load_active_prompt, TASK, TASK))
        # Retry an inflected name only after the context and geocoder agree.
        # Apply the result before canonicalization so ordinary merges and tags see it.
        recovered_surfaces: dict[str, str] = {}
        resolved_before_context = {
            canonical_place_name(ent.entity_text, ent.geocode.display_name or "").casefold()
            for ent in candidates if ent.geocode is not None and ent.geocode.resolved
        }
        unresolved_by_text = {
            ent.entity_text: ent for ent in candidates
            if not place_needs_review(ent) and (ent.geocode is None or not ent.geocode.resolved)
        }
        if unresolved_by_text:
            unresolved_groups = {
                text_: {"surface": text_, "variants": ent.variants or []} for text_, ent in unresolved_by_text.items()
            }
            unresolved_results = classify_place_context_candidates(
                text, doc.title or "", unresolved_groups, doc.id, get_template,
            )
            if unresolved_results:
                from library.db.models import NerContextClassification

                session.add_all([
                    NerContextClassification(
                        document_id=doc.id,
                        entity_type="placeName",
                        entity_text=result["entity_text"],
                        predicted_class=result["predicted_class"],
                        confidence=result["confidence"],
                        rationale=result["rationale"],
                        context_excerpt=result["context"][:2000],
                        model=result["model"],
                        dropped=result["dropped"],
                        prompt_version=result.get("prompt_version"),
                    )
                    for result in unresolved_results
                ])
                for result in unresolved_results:
                    ent = unresolved_by_text.get(result["key"])
                    if (result["predicted_class"] in {"not_place", "part_of_name"} and result["dropped"]
                            and not result["organization"] and ent is not None
                            and ent.place_verification_status != "confirmed" and ent.source != "manual"):
                        ent.place_verification_status = "rejected"
                        ent.place_review_reason = "context_" + result["predicted_class"]
                        _set_place_context_evidence(ent, result)
                recovered = {}
                organizations = [result for result in unresolved_results if result["organization"]]
                for result in organizations:
                    ent = unresolved_by_text.get(result["key"])
                    if ent is not None:
                        _set_place_context_evidence(ent, result)
                        _reclassify_as_organization(session, doc, ent, text)
                for result in unresolved_results:
                    if len(recovered) >= MAX_CONTEXT_GEOCODE_RETRIES:
                        break
                    ent = unresolved_by_text[result["key"]]
                    query = _context_geocode_query(result, ent)
                    if query is None:
                        continue
                    if query not in recovered:
                        recovered[query] = _get_or_create_geocode(session, query)
                    row = recovered[query]
                    if (row is None or not row.resolved or not row.display_name
                            or row.display_name.split(",", 1)[0].strip().casefold() != query.casefold()
                            or canonical_place_name(ent.entity_text, row.display_name).casefold() != query.casefold()):
                        continue
                    ent.geocode = row
                    recovered_surfaces[query.casefold()] = result["entity_text"]
                    resolved_names.append(query)
                    _set_place_context_evidence(ent, result)
                if organizations:
                    logger.info(
                        "Context verification reclassified %d unresolved place(s) as organizations for doc %s: %s",
                        len(organizations), doc.id, [result["key"] for result in organizations],
                    )

        candidates = [ent for ent in candidates if ent.entity_type in PLACE_ENTITY_TYPES]
        before_merge = candidates
        candidates = _canonicalize_and_merge_places(session, candidates, existing=entities)
        # Rows merged into another one are deleted: they must not keep a tag alive at the end.
        merged_away = {id(ent) for ent in before_merge} - {id(ent) for ent in candidates}

        # canonical name -> {"mentions": summed count, "surface": most-mentioned NER form}
        groups: dict[str, dict] = {}
        entity_by_canonical: dict[str, DocumentEntity] = {}
        for ent in candidates:
            if place_needs_review(ent):
                continue
            if ent.geocode is not None and ent.geocode.resolved:
                canonical = canonical_place_name(ent.entity_text, ent.geocode.display_name or "")
                surface = recovered_surfaces.get(canonical.casefold(), ent.entity_text)
                group = groups.setdefault(canonical, {"mentions": 0, "surface": surface, "surface_mentions": 0})
                group.setdefault("variants", []).extend(ent.variants or [])
                mentions = (ent.mention_count or 0) + len(ent.scoped_mentions or [])
                mentions = mentions or 1
                group["mentions"] += mentions
                if mentions > group["surface_mentions"]:
                    group["surface"] = surface
                    group["surface_mentions"] = mentions
                entity_by_canonical[canonical] = ent  # canonicalized above, entity_text == canonical

        tagged: list[str] = []
        if groups:

            # Capitals use per-mention decisions. Recovered names already have a
            # context verdict, unless they also had an independently resolved row.
            context_groups = {
                name: group for name, group in groups.items() if name not in CAPITALS
                and (name.casefold() not in recovered_surfaces or name.casefold() in resolved_before_context)
            }
            context_results = classify_place_context_candidates(
                text, doc.title or "", context_groups, doc.id, get_template,
            ) if context_groups else []
            if context_results:
                from library.db.models import NerContextClassification

                session.add_all([
                    NerContextClassification(
                        document_id=doc.id,
                        entity_type="placeName",
                        entity_text=result["entity_text"],
                        predicted_class=result["predicted_class"],
                        confidence=result["confidence"],
                        rationale=result["rationale"],
                        context_excerpt=result["context"][:2000],
                        model=result["model"],
                        dropped=result["dropped"],
                        prompt_version=result.get("prompt_version"),
                    )
                    for result in context_results
                ])
                dropped_names = [result["key"] for result in context_results if result["dropped"]]
                for name in dropped_names:
                    groups.pop(name, None)
                if dropped_names:
                    logger.info(
                        "Context verification dropped %d non-place mentions for doc %s: %s",
                        len(dropped_names), doc.id, dropped_names,
                    )
                for result in context_results:
                    ent = entity_by_canonical.get(result["key"])
                    if (result["predicted_class"] in {"not_place", "part_of_name"} and result["dropped"]
                            and not result["organization"] and ent is not None
                            and ent.place_verification_status != "confirmed" and ent.source != "manual"):
                        ent.place_verification_status = "rejected"
                        ent.place_review_reason = "context_" + result["predicted_class"]
                        _set_place_context_evidence(ent, result)
                        # A tag written by an earlier run (before this verdict) must not outlive the place.
                        remove_orphaned_tag(session, doc, ent)
                    if not result["organization"]:
                        continue
                    if ent is not None:
                        _set_place_context_evidence(ent, result)
                        _reclassify_as_organization(session, doc, ent, text)

            confirmed = [name for name, g in groups.items() if g["mentions"] >= AUTO_CONFIRM_MENTIONS]
            # The LLM searches the text for mention snippets, so it gets the surface
            # form (present in the text), and confirmations map back to canonical.
            llm_surfaces = {g["surface"]: name for name, g in groups.items() if g["mentions"] < AUTO_CONFIRM_MENTIONS}
            llm_confirmed = []
            provenance = {}
            if llm_surfaces:
                from library.article_tagging import confirm_places_with_llm

                llm_confirmed = [
                    llm_surfaces[s]
                    for s in confirm_places_with_llm(text, doc.title or "", list(llm_surfaces), provenance=provenance)
                    if s in llm_surfaces
                ]
            existing = [t.strip() for t in (doc.tags or "").split(",") if t.strip()]
            existing_set = set(existing)
            versions = {}
            for name in confirmed + llm_confirmed:
                if place_needs_review(entity_by_canonical[name]):
                    continue
                tag = f"miejsce-{_slugify(name)}"
                if tag and tag not in existing_set:
                    tagged.append(tag)
                    existing_set.add(tag)
                    if name in llm_confirmed and "place_relevance" in provenance:
                        versions[tag] = provenance["place_relevance"]
            if tagged:
                from library.document_prompt_provenance import add_tag_versions

                doc.tags = ",".join(existing + tagged)
                add_tag_versions(doc, versions)

        pruned: list[str] = []
        if not unavailable_ids:
            # With the geocoder down some rows are unresolved only for now: their canonical tag may be missing
            # from the supported set, so a pruning pass would delete good tags. Retried on the next refresh.
            pruned = prune_unsupported_place_tags(doc, [ent for ent in entities if id(ent) not in merged_away])

        logger.info(
            "place verification doc=%s: %d geocoded, %d resolved, tags: %s, pruned: %s",
            doc.id, checked, len(resolved_names), tagged or "-", pruned or "-",
        )
        return {"checked": checked, "resolved": resolved_names, "tagged": tagged}
