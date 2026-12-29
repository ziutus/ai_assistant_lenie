"""Read-only assessment of registry records before an explicit organization delete."""

from sqlalchemy import String, cast, func, or_, select, true, union

from library.db.models import (
    DocumentEntity,
    DocumentInformationSource,
    DocumentOrganization,
    DocumentRelationshipRemoval,
    DocumentSourceRelationship,
    EntityRelation,
    EntityRelationEvidence,
    EntityReviewDecision,
    GeoEventOrganization,
    InformationSource,
    InformationSourceAlias,
    Organization,
    OrganizationAlias,
    OrganizationAmbiguousAlias,
    OrganizationCountry,
    OrganizationIdentifier,
    OrganizationRelation,
)
from library.organization_location import COUNTRY_ORGANIZATION_TYPE

CORRECTIONS = (
    "deleted", "rejected", "organization_to_place", "organization_to_person",
    "entity_to_product", "organization_split", "transcription_error", "place_merged",
)
REMOVAL_COUNTS = (
    "relations", "identifiers", "aliases", "countries", "ambiguous_aliases",
    "information_sources", "document_information_sources", "information_source_aliases",
)


def _count(model, *conditions):
    return select(func.count()).select_from(model).where(*conditions).correlate(
        Organization, InformationSource,
    ).scalar_subquery()


def _has_documents():
    return select(DocumentOrganization.id).where(
        DocumentOrganization.organization_id == Organization.id,
    ).exists()


def deletion_facts(session, organization_ids):
    """Load bounded batches of shared deletion facts, using the caller's transaction."""
    from library.entity_relations_service import touching
    from library.information_provenance import removable_ner_source_link

    org_id = Organization.id
    source_id = InformationSource.id
    relation = touching("organization", org_id)
    active_relations = _count(EntityRelation, relation, EntityRelation.status != "rejected")
    counts = {
        "documents": _count(DocumentOrganization, DocumentOrganization.organization_id == org_id),
        "events": _count(GeoEventOrganization, GeoEventOrganization.organization_id == org_id),
        "active_relations": active_relations,
        "entity_relations": _count(EntityRelation, relation),
        "entity_relation_evidence": _count(
            EntityRelationEvidence,
            EntityRelationEvidence.relation_id.in_(select(EntityRelation.id).where(relation).correlate(Organization)),
        ),
        "relations": _count(OrganizationRelation, OrganizationRelation.organization_id == org_id),
        "related_organization_links": _count(
            OrganizationRelation, OrganizationRelation.related_organization_id == org_id,
            OrganizationRelation.organization_id != org_id,
        ),
        "identifiers": _count(OrganizationIdentifier, OrganizationIdentifier.organization_id == org_id),
        "aliases": _count(OrganizationAlias, OrganizationAlias.organization_id == org_id),
        "curated_aliases": _count(
            OrganizationAlias, OrganizationAlias.organization_id == org_id,
            or_(OrganizationAlias.created_by != "ner", OrganizationAlias.alias_kind != "ner_observed"),
        ),
        "countries": _count(OrganizationCountry, OrganizationCountry.organization_id == org_id),
        "ambiguous_aliases": _count(OrganizationAmbiguousAlias, OrganizationAmbiguousAlias.organization_id == org_id),
        "document_information_sources": _count(DocumentInformationSource, DocumentInformationSource.source_id == source_id),
        "protected_source_links": _count(
            DocumentInformationSource, DocumentInformationSource.source_id == source_id,
            removable_ner_source_link().is_not(True),
        ),
        "information_source_aliases": _count(InformationSourceAlias, InformationSourceAlias.source_id == source_id),
    }
    query = select(
        Organization, InformationSource, *(value.label(key) for key, value in counts.items()),
    ).outerjoin(InformationSource, InformationSource.organization_id == org_id).where(
        org_id.in_(organization_ids),
    ).order_by(org_id)
    return session.execute(query).all()


def deletion_blockers(organization, source, facts):
    """Return blockers in DELETE's precedence order, with stable codes for the preview."""
    blockers = []
    if organization.organization_type == COUNTRY_ORGANIZATION_TYPE:
        blockers.append(("country", "To organizacja-państwo (typ country) i nie można jej usunąć.", {}))
    if facts["active_relations"]:
        blockers.append(("active_relations", "Organizacja ma nieodrzucone relacje. Najpierw ją scal lub usuń relacje.", {}))
    if documents := facts["documents"]:
        blockers.append((
            "documents",
            f"Organizacja jest powiązana z dokumentami ({documents}). Najpierw ją scal lub usuń powiązania.",
            {"documents": documents},
        ))
    if events := facts["events"]:
        blockers.append((
            "events", f"Organizacja jest powiązana z wydarzeniami ({events}).",
            {"events": events},
        ))
    if source is not None and (
        source.domain or source.description or source.source_type not in (None, "organization")
        or facts["protected_source_links"]
    ):
        blockers.append((
            "protected_source", "Do organizacji jest przypisane źródło informacji z danymi lub powiązaniami do zachowania.",
            {"information_source_id": source.id},
        ))
    return blockers


def removal_counts(source, facts):
    return {
        key: int(source is not None) if key == "information_sources" else facts[key]
        for key in REMOVAL_COUNTS
    }


def _registry_data(org):
    return any((
        org.organization_type, org.description, org.headquarters_address, org.latitude is not None,
        org.longitude is not None, org.website, org.wikipedia_url, org.links, org.obsidian_note_path,
        org.primary_note_document_id, org.founded_on, org.dissolved_on, org.review_prompt_versions,
    ))


def _live_names(session, names):
    """Read exact normalized names in org mentions (including variants) and named relationships."""
    def normalized(value):
        return func.lower(func.trim(func.regexp_replace(value, r"\s+", " ", "g")))

    variants = func.unnest(DocumentEntity.variants).table_valued("name").render_derived()
    entity_name = normalized(DocumentEntity.entity_text)
    variant_name = normalized(variants.c.name)
    subject = normalized(DocumentSourceRelationship.subject_name)
    obj = normalized(DocumentSourceRelationship.object_name)
    org_entity = DocumentEntity.entity_type == "orgName"
    return set(session.scalars(union(
        select(entity_name).where(org_entity, entity_name.in_(names)),
        select(variant_name).select_from(DocumentEntity).join(variants, true()).where(
            org_entity, variant_name.in_(names),
        ),
        select(subject).where(subject.in_(names)),
        select(obj).where(obj.in_(names)),
    )))


def _corrections(session, ids):
    """Link evidence by registry ID and, for old editor deletes, the original entity ID."""
    removal = DocumentRelationshipRemoval
    review = EntityReviewDecision
    organization_id = cast(removal.snapshot["organization_id"].as_string(), String)
    correction = removal.snapshot["decision"].as_string()
    query = select(
        organization_id, removal.document_id, func.coalesce(correction, review.decision),
    ).outerjoin(review, (
        (removal.removal_reason == "entity_editor_delete")
        & (review.document_id == removal.document_id)
        & (cast(review.document_entity_id, String) == cast(removal.snapshot["document_entity_id"].as_string(), String))
        & (review.entity_type == "orgName")
        & (review.decision.in_(CORRECTIONS))
    )).where(
        removal.relation_type == "organization",
        organization_id.in_([str(value) for value in ids]),
        or_(
            (removal.removal_reason == "organization_entity_correction") & (correction.in_(CORRECTIONS)),
            review.id.is_not(None),
        ),
    ).order_by(removal.id.desc(), review.id.desc())
    result = {}
    for org_id, document_id, decision in session.execute(query):
        result.setdefault(int(org_id), {"document_id": document_id, "decision": decision})
    return result


def _preview_record(row, live_names, correction):
    org, source = row[:2]
    facts = row._mapping
    blockers = deletion_blockers(org, source, facts)
    reasons = [code for code, _, _ in blockers]
    if _registry_data(org):
        reasons.append("registry_details")
    reasons.extend(code for code in (
        "identifiers", "countries", "ambiguous_aliases", "curated_aliases", "related_organization_links",
        "information_source_aliases",
    ) if facts[code])
    if facts["relations"] or facts["entity_relations"] > facts["active_relations"]:
        reasons.append("other_relations")
    if live_names:
        reasons.append("live_name")
    if correction is None:
        reasons.append("no_confirmed_correction")

    would_remove = None
    if not blockers:
        would_remove = removal_counts(source, facts)
        would_remove.update(entity_relations=facts["entity_relations"],
                            entity_relation_evidence=facts["entity_relation_evidence"])
    decision = "blocked" if blockers else "review" if reasons else "recommended"
    return {
        "id": org.id,
        "canonical_name": org.canonical_name,
        "organization_type": org.organization_type,
        "can_delete": not blockers,
        "decision": decision,
        "reasons": reasons,
        "would_remove": would_remove,
        "would_unlink": None if blockers else {"related_organization_links": facts["related_organization_links"]},
        "correction": correction,
    }


def cleanup_preview(session, *, offset, limit):
    """Preview organizations with no document links in stable registry ID order."""
    orphaned = ~_has_documents()
    total = session.scalar(select(func.count()).select_from(Organization).where(orphaned))
    page = {"items": [], "total": total, "offset": offset, "limit": limit}
    if offset >= total:
        return page
    ids = list(session.scalars(
        select(Organization.id).where(orphaned).order_by(Organization.id).offset(offset).limit(limit),
    ))
    if not ids:
        return page
    rows = deletion_facts(session, ids)
    names = {row[0].id: {" ".join(row[0].canonical_name.lower().split())} for row in rows}
    for org_id, alias in session.execute(
        select(OrganizationAlias.organization_id, OrganizationAlias.alias).where(OrganizationAlias.organization_id.in_(ids)),
    ):
        if org_id in names:
            names[org_id].add(" ".join(alias.lower().split()))
    live_names = _live_names(session, set().union(*names.values()))
    corrections = _corrections(session, ids)
    page["items"] = [
        _preview_record(row, names[row[0].id] & live_names, corrections.get(row[0].id))
        for row in rows
    ]
    return page
