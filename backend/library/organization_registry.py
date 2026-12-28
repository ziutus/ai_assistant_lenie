"""Global organization registry — canonical orgName resolution (NER).

docs/adr/adr-038-organization-registry-global-aliases.md: a one-off manual merge of two orgName
spellings (e.g. "Interia"/"Interii") must apply globally — in the current
document, in already-saved documents, and on future NER runs. Deliberately
simpler than library/person_registry.py: exact-match resolution only, no
Wikidata/LLM disambiguation, no fuzzy auto-merge. A merge decision made once
(manually, via merge()) must never silently reverse itself.
"""

import logging
import re
from difflib import SequenceMatcher

from sqlalchemy import func, select
from unidecode import unidecode

from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.common_word_media import is_common_word_media
from library.org_descriptors import identity_variants, is_descriptor

from library.db.models import (
    DocumentEntity,
    DocumentOrganization,
    Organization,
    OrganizationAlias,
    OrganizationAmbiguousAlias,
)
from library.ner_normalization import normalize_ner_text
from library.organization_location import COUNTRY_ORGANIZATION_TYPE

TASK = "organization_alias_context_resolution"
logger = logging.getLogger(__name__)

CONFIDENCE_ALIAS_MATCHED = "alias_matched"
CONFIDENCE_CANONICAL_MATCHED = "canonical_matched"
CONFIDENCE_MANUAL_CONFIRMED = "manual_confirmed"
CONFIDENCE_NEEDS_REVIEW = "needs_review"
CONFIDENCE_CONTEXT_LLM_MATCHED = "context_llm_matched"
INFLECTION_ENDINGS = frozenset({"a", "u", "e", "y", "i", "ie", "em", "om", "ow", "owi", "iem", "ami", "ach"})


def find_inflected_base_organization(session, name: str) -> Organization | None:
    """Resolve a one-word inflection only when all matching bases identify one organization."""
    if len(name) < 5 or "." in name or any(char.isspace() for char in name):
        return None
    normalized = unidecode(name).lower()
    first = name[:4].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = first + "%"
    organizations = session.execute(
        select(Organization).where(Organization.canonical_name.ilike(pattern, escape="\\"))
    ).scalars().all()
    aliases = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.alias.ilike(pattern, escape="\\"))
    ).scalars().all()
    candidates = [(org.canonical_name, org) for org in organizations]
    candidates.extend((alias.alias, alias.organization) for alias in aliases)
    matches = {}
    for base, org in candidates:
        if len(base) < 4 or "." in base or any(char.isspace() for char in base):
            continue
        base = unidecode(base).lower()
        if len(base) >= 4 and normalized.startswith(base) and normalized[len(base):] in INFLECTION_ENDINGS:
            matches[org.id] = org
            if len(matches) > 1:
                return None
    return next(iter(matches.values()), None)


class AliasConflictError(Exception):
    """The alias already belongs to a different organization (maps to HTTP 409)."""

    def __init__(self, alias: str, existing_organization_id: int):
        super().__init__(f"alias {alias!r} already belongs to organization {existing_organization_id}")
        self.alias = alias
        self.existing_organization_id = existing_organization_id


def normalize_alias(value: str) -> str:
    """NFC + strip + casefold — no diacritic stripping, no fuzzy folding."""
    return normalize_ner_text(value).casefold()


def find_organization_by_phrase(session, phrase: str, *, min_ratio: float = 0.9) -> Organization | None:
    """Read-only fuzzy lookup of multi-word names with a shared first word."""
    def normalized(value):
        return " ".join(unidecode(value).lower().replace("-", " ").split())

    words = phrase.split()
    if len(words) < 2:
        return None
    first = words[0].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = first + " %"
    organizations = session.execute(
        select(Organization).where(Organization.canonical_name.ilike(pattern, escape="\\"))
    ).scalars().all()
    aliases = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.alias.ilike(pattern, escape="\\"))
    ).scalars().all()
    candidates = [(org.canonical_name, org) for org in organizations]
    candidates.extend((alias.alias, alias.organization) for alias in aliases)
    scores = {}
    for name, org in candidates:
        if len(name.split()) < 2:
            continue
        ratio = SequenceMatcher(None, normalized(phrase), normalized(name)).ratio()
        if ratio >= min_ratio and (org.id not in scores or ratio > scores[org.id][0]):
            scores[org.id] = (ratio, org)
    if not scores:
        return None
    best = max(score for score, _ in scores.values())
    winners = [org for score, org in scores.values() if score == best]
    return winners[0] if len(winners) == 1 else None


def ambiguous_alias_candidates(session, alias: str) -> list[OrganizationAmbiguousAlias]:
    """Return approved meanings of a context-dependent alias.

    Callers must resolve a result using document context; this helper never
    selects a candidate itself and must not be used by ``resolve_alias()``.
    """
    normalized = normalize_alias(alias)
    if not normalized:
        return []
    return session.execute(
        select(OrganizationAmbiguousAlias)
        .where(
            OrganizationAmbiguousAlias.normalized_alias == normalized,
            OrganizationAmbiguousAlias.status == "approved",
        )
        .order_by(OrganizationAmbiguousAlias.id)
    ).scalars().all()


def ambiguous_alias_candidates_for_forms(
    session, forms: list[str],
) -> tuple[str, list[OrganizationAmbiguousAlias]]:
    """Find approved ambiguous meanings for the first of ``forms`` that has any.

    A NER group is named after spaCy's lemma, which for proper names is often
    still an inflected form ("Kongresie", "senat"), while the lowercase or
    nominative form sits in the group's surface variants. Looking only at the
    group name therefore misses a curated ``Kongres``/``Senat`` alias, so the
    caller passes the name followed by every variant. Returns ``(surface form
    that matched, candidates)`` — ``("", [])`` when no form is ambiguous. One
    query regardless of how many forms there are.
    """
    surface_by_key: dict[str, str] = {}
    for form in forms:
        key = normalize_alias(form)
        if key and key not in surface_by_key:
            surface_by_key[key] = form
    if not surface_by_key:
        return "", []
    rows = session.execute(
        select(OrganizationAmbiguousAlias)
        .where(
            OrganizationAmbiguousAlias.normalized_alias.in_(list(surface_by_key)),
            OrganizationAmbiguousAlias.status == "approved",
        )
        .order_by(OrganizationAmbiguousAlias.id)
    ).scalars().all()
    by_key: dict[str, list[OrganizationAmbiguousAlias]] = {}
    for row in rows:
        by_key.setdefault(row.normalized_alias, []).append(row)
    for key, surface in surface_by_key.items():
        if key in by_key:
            return surface, by_key[key]
    return "", []


def select_ambiguous_alias_candidate_with_llm(
    text: str,
    title: str,
    alias: str,
    candidates: list[OrganizationAmbiguousAlias],
    extra_context: str = "",
    *,
    get_template=None,
    evidence: dict | None = None,
) -> Organization | None:
    """Choose one candidate from a closed list using only local document context.

    ``alias`` may be a short abbreviation ("RSF") or a full multi-word name
    that happens to collide with an unrelated organization's name ("Africa
    Corps" — the Russian 2023+ formation vs. a rendering of WWII's "Afrika
    Korps", or a bare "Senat" — the US, the Polish or another one).  ``None``
    is a valid, safe outcome: callers must keep the mention unresolved rather
    than turn this decision into a global alias.  ``extra_context`` (channel,
    publication date, country tags) is passed to the model as additional cues
    next to the title. The document resolver supplies a cached template getter
    and records the selected organization's prompt evidence in ``evidence``.
    """
    if len(candidates) < 2:
        return None

    snippets = []
    pattern = re.compile(rf".{{0,420}}\b{re.escape(alias)}\b.{{0,420}}", re.IGNORECASE | re.DOTALL)
    for match in pattern.finditer(text):
        snippets.append(match.group(0).replace("\n", " ").strip())
        if len(snippets) == 4:
            break
    if not snippets:
        return None

    options = "\n".join(
        f"{candidate.id}: {candidate.organization.canonical_name} — "
        f"{candidate.context_hint or 'brak wskazówki'}"
        for candidate in candidates
    )
    try:
        from library.ai import ai_ask
        from library.article_tagging import _tagging_model

        template = get_template() if get_template else load_active_prompt(TASK, TASK)
        prompt = resolve_document_analysis_prompt(
            TASK, template, alias=alias, title=title, options=options,
            extra_context=extra_context, snippets="\n---\n".join(snippets),
        )
        response = ai_ask(
            prompt.user,
            prompt_version=prompt.label,
            model=_tagging_model(),
            temperature=0.0,
            max_token_count=20,
            operation="organization_alias_context_resolution",
        )
        selected = re.search(r"\b\d+\b", response.response_text.strip())
        if selected is None:
            return None
        candidate_id = int(selected.group(0))
        organization = next((candidate.organization for candidate in candidates if candidate.id == candidate_id), None)
        if organization is not None and evidence is not None:
            evidence.update(kind="organization_alias", form=alias, organization_id=organization.id,
                            prompt_version=prompt.label)
        return organization
    except Exception:
        logger.exception("organization alias context resolution failed for %r", alias)
        return None


def resolve_alias(session, name: str) -> Organization | None:
    """Exact match: first organization_aliases.normalized_alias, then canonical_name.

    No fuzzy matching, no LLM — an unresolved name simply creates a new
    Organization (see get_or_create()).
    """
    normalized = normalize_alias(name)
    if not normalized:
        return None
    alias = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
    ).scalars().first()
    if alias is not None:
        return alias.organization
    # canonical_name has no functional normalized index (small table, exact
    # NFC+casefold match only matters here) — compare in Python like the
    # rest of the NER pipeline (entity_service.is_excluded, filter_entities_to_text).
    for org in session.execute(select(Organization)).scalars().all():
        if normalize_alias(org.canonical_name) == normalized:
            return org
    return None


def _is_document_only_variant(value: str) -> bool:
    return is_descriptor(value) or is_common_word_media(value)


def _observe_variant(session, organization: Organization, alias: str) -> None:
    """Silently record a surface variant seen for an already-resolved organization.

    Never raises: a variant colliding with a different organization's alias is
    a sign of ambiguity the automatic pipeline must not resolve on its own, so
    it is skipped (unlike add_alias(), which is the explicit/manual path and
    does raise on conflict).
    """
    if _is_document_only_variant(alias):
        return
    normalized = normalize_alias(alias)
    if not normalized or normalized == normalize_alias(organization.canonical_name):
        return
    existing = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
    ).scalars().first()
    if existing is not None:
        if existing.organization_id != organization.id:
            logger.info(
                "organization_registry: skipping ambiguous auto-alias %r (belongs to org %s, not %s)",
                alias, existing.organization_id, organization.id,
            )
        return
    session.add(OrganizationAlias(
        organization=organization, alias=alias, normalized_alias=normalized,
        alias_kind="ner_observed", created_by="ner",
    ))


def get_or_create(session, canonical_name: str, variants: list[str] | None = None) -> Organization:
    """Resolve a (already NER-group-merged) organization name to a registry row.

    Thin wrapper over resolve_or_create() for callers that don't need the
    match-confidence classification.
    """
    organization, _confidence = resolve_or_create(session, canonical_name, variants)
    return organization


def resolve_or_create(session, canonical_name: str, variants: list[str] | None = None, *,
                      nominative=None) -> tuple[Organization, str]:
    """Like get_or_create(), but also reports how the match was made.

    Returns (organization, confidence) where confidence is
    CONFIDENCE_ALIAS_MATCHED (found via organization_aliases), or
    CONFIDENCE_CANONICAL_MATCHED (found via a direct canonical_name compare,
    or a brand-new organization whose canonical name IS this mention).
    Matched organizations get their new surface variants recorded as
    ner_observed aliases (audit/removable); a genuinely new name creates a
    fresh Organization with no aliases beyond what's passed in — canonical_name
    itself needs no alias row (resolve_alias() checks canonical_name directly).

    ``nominative(name)`` is asked only when nothing matched: it may return the
    nominative of an inflected multiword name (library/org_nominative.py), which
    is then looked up again or becomes the new row's name, the surface its alias.
    """
    variants = [value for value in (variants or []) if not _is_document_only_variant(value)]
    names_to_try = [canonical_name, *variants]
    organization: Organization | None = None
    confidence = CONFIDENCE_CANONICAL_MATCHED
    for name in names_to_try:
        normalized = normalize_alias(name)
        if not normalized:
            continue
        alias = session.execute(
            select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
        ).scalars().first()
        if alias is not None:
            organization = alias.organization
            confidence = CONFIDENCE_ALIAS_MATCHED
            break
    if organization is None:
        organization = resolve_alias(session, canonical_name)
        if organization is None:
            for variant in variants:
                organization = resolve_alias(session, variant)
                if organization is not None:
                    break
        confidence = CONFIDENCE_CANONICAL_MATCHED

    if organization is None:
        try:
            organization = find_inflected_base_organization(session, canonical_name)
        except Exception:
            logger.exception("organization inflection lookup failed for %r", canonical_name)
        if organization is not None:
            confidence = CONFIDENCE_ALIAS_MATCHED

    if organization is None:
        proposed = nominative(canonical_name) if nominative is not None else None
        if proposed:
            organization = resolve_alias(session, proposed)
        if organization is None:
            organization = Organization(canonical_name=proposed or canonical_name)
            session.add(organization)
            session.flush()
            for variant in names_to_try:
                _observe_variant(session, organization, variant)
            return organization, CONFIDENCE_CANONICAL_MATCHED

    for name in names_to_try:
        _observe_variant(session, organization, name)
    return organization, confidence


def add_alias(session, organization: Organization, alias: str, *,
              alias_kind: str = "manual", created_by: str = "manual") -> OrganizationAlias:
    """Register a global alias. Idempotent for the same organization, 409-worthy otherwise."""
    normalized = normalize_alias(alias)
    existing = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
    ).scalars().first()
    if existing is not None:
        if existing.organization_id != organization.id:
            raise AliasConflictError(alias, existing.organization_id)
        return existing
    row = OrganizationAlias(
        organization=organization, alias=alias, normalized_alias=normalized,
        alias_kind=alias_kind, created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


def rename(session, organization: Organization, new_canonical_name: str) -> Organization:
    """Change canonical_name, keeping the old name resolvable as an alias.

    Needed after merge() consolidates duplicate rows: the surviving
    canonical_name is whatever the target already had (often a raw,
    pre-Faza-1/5 NER lemma dump, e.g. "unia europejski") and merge() never
    rewrites it. Raises AliasConflictError if the new name is already a
    different organization's alias/canonical name — a rename must never
    silently steal another organization's identity.
    """
    new_name = normalize_ner_text(new_canonical_name)
    if not new_name:
        raise ValueError("new_canonical_name must not be empty")
    if new_name == organization.canonical_name:
        return organization

    normalized = normalize_alias(new_name)
    conflict = session.execute(
        select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
    ).scalars().first()
    if conflict is not None and conflict.organization_id != organization.id:
        raise AliasConflictError(new_name, conflict.organization_id)
    for other in session.execute(select(Organization)).scalars().all():
        if other.id != organization.id and normalize_alias(other.canonical_name) == normalized:
            raise AliasConflictError(new_name, other.id)

    old_name = organization.canonical_name
    add_alias(session, organization, old_name, alias_kind="manual", created_by="manual")
    if conflict is not None and conflict.organization_id == organization.id:
        session.delete(conflict)
    organization.canonical_name = new_name
    session.flush()
    return organization


class OrganizationInUseError(Exception):
    """The organization cannot be deleted: something still depends on it (``reason`` says what)."""

    def __init__(self, reason: str, **counts: int):
        super().__init__(reason)
        self.reason = reason
        self.counts = counts


def delete_unused_organization(session, organization: Organization) -> dict[str, int]:
    """Delete an organization that nothing depends on (typically an orphan left by a split or a rename).

    A source without curated details can go with the organization if all its document links
    are disposable NER guesses. Returns removal counts and leaves committing to the caller.
    """
    from library.db.models import DocumentInformationSource, InformationSource, OrganizationCountry, OrganizationRelation
    from library.information_provenance import removable_ner_source_link, remove_ner_source_links

    if organization.organization_type == COUNTRY_ORGANIZATION_TYPE:
        raise OrganizationInUseError("To organizacja-państwo (typ country) i nie można jej usunąć.")
    # Hold the parent rows while checking their children so a concurrent insert cannot
    # add a new FK reference between the eligibility check and the cascading delete.
    session.scalar(select(Organization.id).where(Organization.id == organization.id).with_for_update())
    from library.entity_relations_service import has_relations
    if has_relations(session, "organization", organization.id):
        raise OrganizationInUseError("Organizacja ma nieodrzucone relacje. Najpierw ją scal lub usuń relacje.")
    documents = session.execute(
        select(func.count()).select_from(DocumentOrganization)
        .where(DocumentOrganization.organization_id == organization.id)
    ).scalar() or 0
    if documents:
        raise OrganizationInUseError(
            f"Organizacja jest powiązana z dokumentami ({documents}). Najpierw ją scal lub usuń powiązania.",
            documents=documents,
        )
    source = session.scalar(select(InformationSource).where(
        InformationSource.organization_id == organization.id,
    ).with_for_update().execution_options(populate_existing=True))
    source_links = []
    if source is not None:
        # A non-default type may have been set by hand. The registry does not
        # track field provenance, so preserve it along with domain and description.
        has_details = bool(source.domain or source.description) or source.source_type not in (None, "organization")
        # Lock existing links as well: a reviewer can update one without changing its FK.
        links = session.execute(select(DocumentInformationSource, removable_ner_source_link()).where(
            DocumentInformationSource.source_id == source.id,
        ).with_for_update().execution_options(populate_existing=True)).all()
        if has_details or any(not removable for _, removable in links):
            raise OrganizationInUseError(
                "Do organizacji jest przypisane źródło informacji z danymi lub powiązaniami do zachowania.",
                information_source_id=source.id,
            )
        source_links = [link for link, _ in links]
    removed = {
        "relations": session.scalar(select(func.count()).select_from(OrganizationRelation).where(
            OrganizationRelation.organization_id == organization.id)) or 0,
        "identifiers": len(organization.identifiers),
        "aliases": session.execute(
            select(func.count()).select_from(OrganizationAlias).where(OrganizationAlias.organization_id == organization.id)
        ).scalar() or 0,
        "countries": session.execute(
            select(func.count()).select_from(OrganizationCountry)
            .where(OrganizationCountry.organization_id == organization.id)
        ).scalar() or 0,
        "ambiguous_aliases": session.execute(
            select(func.count()).select_from(OrganizationAmbiguousAlias)
            .where(OrganizationAmbiguousAlias.organization_id == organization.id)
        ).scalar() or 0,
        "information_sources": int(source is not None),
        "document_information_sources": len(source_links),
        "information_source_aliases": len(source.aliases) if source is not None else 0,
    }
    if source is not None:
        remove_ner_source_links(session, source_links, reason="organization_delete")
        # The ORM cascades observed aliases. Flush audited document-link deletes
        # and the source before removing its parent organization.
        session.delete(source)
        session.flush()
    session.delete(organization)
    session.flush()
    return removed


def _delete_organization_if_orphaned(session, organization_id: int) -> bool:
    """Delete the Organization row when no document_organizations links point at it."""
    remaining = session.execute(
        select(func.count()).select_from(DocumentOrganization)
        .where(DocumentOrganization.organization_id == organization_id)
    ).scalar()
    if remaining:
        return False
    from library.entity_relations_service import has_relations
    if has_relations(session, "organization", organization_id):
        return False
    organization = session.get(Organization, organization_id)
    if organization is None or organization.identifiers:
        return False
    session.delete(organization)
    return True


def merge(session, source_organization_id: int, target_organization_id: int, *,
          make_global_alias: bool = True) -> dict:
    """Merge source organization into target: re-point links, keep or drop the global alias.

    Re-points every document_organizations row from source to target (merging
    duplicates on unique(document_id, organization_id) instead of violating
    it), transfers source's aliases to target, and — when make_global_alias is
    True — registers the source's own canonical_name as a target alias so
    future NER runs resolve it automatically. Source is deleted once orphaned.
    """
    if source_organization_id == target_organization_id:
        raise ValueError("source_organization_id points at the same organization as target")

    source = session.get(Organization, source_organization_id)
    target = session.get(Organization, target_organization_id)
    if source is None or target is None:
        raise LookupError("organization not found")
    if (source.organization_type == COUNTRY_ORGANIZATION_TYPE
            and target.organization_type != COUNTRY_ORGANIZATION_TYPE):
        # A country entity carries its Obsidian note and kraj-* identity; folding it
        # into an ordinary organization would delete that. Merge the other way round.
        raise ValueError("a country organization cannot be merged into a non-country organization")

    if make_global_alias:
        add_alias(session, target, source.canonical_name, alias_kind="manual", created_by="manual")

    for alias in list(source.aliases):
        normalized = alias.normalized_alias
        already_on_target = session.execute(
            select(OrganizationAlias).where(OrganizationAlias.normalized_alias == normalized)
        ).scalars().first()
        if already_on_target is not None and already_on_target.organization_id == target.id:
            session.delete(alias)
        else:
            # Reassign through the relationship (not the raw FK column):
            # OrganizationAlias.organization is back_populates="aliases" with
            # cascade="all, delete-orphan" on the Organization side. Setting
            # only alias.organization_id left the object still tracked as a
            # member of source.aliases in the unit of work, so SQLAlchemy
            # silently deleted it as an "orphan" at flush instead of moving
            # it — confirmed live: merging org 277 into 186 dropped 277's
            # only correct alias ("Organizacja Narodów Zjednoczonych")
            # without error. alias.organization = target updates both
            # collections and avoids the false orphan.
            alias.organization = target

    from library.entity_service import clear_entity_prompt_provenance

    source_links = session.execute(
        select(DocumentOrganization).where(DocumentOrganization.organization_id == source.id)
    ).scalars().all()
    for link in source_links:
        if link.document_entity_id is not None:
            entity = session.get(DocumentEntity, link.document_entity_id)
            if entity is not None:
                clear_entity_prompt_provenance(entity)
        existing = session.execute(
            select(DocumentOrganization).where(
                DocumentOrganization.document_id == link.document_id,
                DocumentOrganization.organization_id == target.id,
            )
        ).scalars().first()
        if existing is not None:
            session.delete(link)
        else:
            link.organization_id = target.id
    session.flush()

    # Country ties and headquarters/website/note must move before the source
    # row is deleted (organization_countries cascades on delete).
    from library.organization_location import absorb_organization
    absorb_organization(session, source, target)
    session.flush()

    organization_deleted = _delete_organization_if_orphaned(session, source.id)
    return {
        "organization_id": target.id,
        "canonical_name": target.canonical_name,
        "source_organization_id": source.id,
        "source_organization_deleted": organization_deleted,
    }


def merge_ner_groups(org_groups: dict[str, dict]) -> dict[str, dict]:
    """Merge orgName groups from one NER extraction when they refer to the same name.

    org_groups: {entity_text: {"count": int, "variants": list[str]}}, orgName
    only. When one group's canonical name shows up as a variant of another
    group (or vice versa), they are the same organization mis-split by
    lemmatization (docs/adr/adr-038-organization-registry-global-aliases.md reference case:
    "Interia"/"Interii"). Uses union-find so three-or-more-way overlaps merge
    transitively. The surviving display name is whichever original group has
    the richer variant set (ties: higher mention count, then name) — the
    actual canonical spelling is decided later by organization_registry.get_or_create().
    """
    names = list(org_groups.keys())
    parent = {name: name for name in names}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    key_to_name: dict[str, str] = {}
    for name, group in org_groups.items():
        for key in {name.casefold(), *(v.casefold() for v in identity_variants(group))}:
            if key in key_to_name:
                union(name, key_to_name[key])
            else:
                key_to_name[key] = name

    clusters: dict[str, list[str]] = {}
    for name in names:
        clusters.setdefault(find(name), []).append(name)

    merged: dict[str, dict] = {}
    for members in clusters.values():
        def sort_key(member_name: str) -> tuple:
            group = org_groups[member_name]
            return (len(set(identity_variants(group))), group.get("count", 0), member_name)

        canonical_member = max(members, key=sort_key)
        total_count = sum(org_groups[m].get("count", 0) for m in members)
        variant_set: dict[str, str] = {}
        for member_name in members:
            group = org_groups[member_name]
            for value in [member_name, *group.get("variants", [])]:
                variant_set.setdefault(value.casefold(), value)
        canonical_key = canonical_member.casefold()
        variant_set.pop(canonical_key, None)
        merged[canonical_member] = {"count": total_count, "variants": list(variant_set.values())}
        if all(org_groups[m].get("inflected_only") for m in members):
            merged[canonical_member]["inflected_only"] = True
        descriptors = list(dict.fromkeys(
            value for member in members for value in org_groups[member].get("descriptor_variants", [])
        ))
        if descriptors:
            merged[canonical_member]["descriptor_variants"] = descriptors
        evidence = [item for member in members for item in org_groups[member].get("prompt_evidence", [])]
        if evidence:
            merged[canonical_member]["prompt_evidence"] = evidence
    return merged
