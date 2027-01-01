"""Read-only deletion previews and explicit organization removal."""

import json
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from library import organization_cleanup as cleanup
from library.db.models import (
    DocumentInformationSource,
    DocumentOrganization,
    DocumentRelationshipRemoval,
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
from library.organization_registry import OrganizationInUseError, delete_unused_organization


def create_cleanup_tables(connection):
    # The SQLAlchemy models use PostgreSQL JSONB. SQLite supports reading the same
    # audit JSON, but this harness leaves the untested column types and FK DDL out.
    for model in (
        Organization, OrganizationAlias, OrganizationAmbiguousAlias, OrganizationCountry, OrganizationIdentifier,
        OrganizationRelation, EntityRelation, EntityRelationEvidence, GeoEventOrganization, DocumentOrganization,
        DocumentInformationSource, InformationSource, InformationSourceAlias, DocumentRelationshipRemoval, EntityReviewDecision,
    ):
        columns = ["id INTEGER PRIMARY KEY"] + [col.name for col in model.__table__.columns if col.name != "id"]
        connection.execute(text(f"CREATE TABLE IF NOT EXISTS {model.__tablename__} ({', '.join(columns)})"))


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        create_cleanup_tables(connection)
    with Session(engine) as db:
        yield db
    engine.dispose()


def add_org(session, org_id, name="Meta Stone", **fields):
    org = Organization(id=org_id, canonical_name=name, **fields)
    session.add(org)
    session.flush()
    return org


def add_source(session, org, **fields):
    source = InformationSource(id=242, canonical_name=org.canonical_name, organization_id=org.id, **fields)
    session.add(source)
    session.flush()
    return source


def add_source_link(session, source, **fields):
    fields = {
        "extraction_method": "ner_context_rule", "review_status": "auto_accepted", "raw_mention": "Meta Stone",
        "role": "cited", **fields,
    }
    link = DocumentInformationSource(document_id=11137, source_id=source.id, **fields)
    session.add(link)
    session.flush()
    return link


def add_correction(session, org, reason, snapshot, doc_id=11137):
    session.execute(text(
        "INSERT INTO document_relationship_removals (document_id, relation_type, removal_reason, snapshot) "
        "VALUES (:doc_id, 'organization', :reason, :snapshot)"
    ), {"doc_id": doc_id, "reason": reason, "snapshot": json.dumps({"organization_id": org.id, **snapshot})})


def preview(session, **kwargs):
    # PostgreSQL's variant lookup uses an array-expansion query. Supply its
    # result separately to exercise the other real query paths in SQLite.
    defaults = {"offset": 0, "limit": 25, **kwargs}
    with patch.object(cleanup, "_live_names", return_value=set()):
        return cleanup.cleanup_preview(session, **defaults)


def test_preview_is_read_only_and_paginates_orphans_in_id_order(session):
    for org_id in (9, 3, 5, 1):
        add_org(session, org_id, f"Name {org_id}")
    session.add(DocumentOrganization(document_id=1, organization_id=5))
    session.flush()
    statements = []

    @event.listens_for(session.bind, "before_cursor_execute")
    def record_statement(_connection, _cursor, statement, _params, _context, _many):
        statements.append(statement.strip().split()[0].upper())

    result = preview(session, offset=1, limit=2)
    assert [row["id"] for row in result["items"]] == [3, 9]
    assert (result["offset"], result["limit"], result["total"]) == (1, 2, 3)
    assert preview(session, offset=3)["items"] == []
    assert statements and set(statements) == {"SELECT"}


def test_preview_agrees_with_delete_for_disposable_source(session):
    org = add_org(session, 1243)
    source = add_source(session, org, source_type="organization")
    source_id = source.id
    link = add_source_link(session, source, review_status="needs_review")
    link_id = link.id
    add_correction(session, org, "organization_entity_correction", {"decision": "organization_split"})

    row = preview(session)["items"][0]
    assert (row["can_delete"], row["decision"], row["reasons"]) == (True, "recommended", [])
    assert row["correction"] == {"document_id": 11137, "decision": "organization_split"}
    assert row["would_remove"]["document_information_sources"] == 1
    assert row["would_remove"]["information_sources"] == 1
    removed = delete_unused_organization(session, org)
    assert row["would_remove"] == {**removed, "entity_relations": 0, "entity_relation_evidence": 0}
    assert session.get(InformationSource, source_id) is None
    assert session.get(Organization, 1243) is None
    audit = session.scalar(select(DocumentRelationshipRemoval).where(
        DocumentRelationshipRemoval.removal_reason == "organization_delete",
    ))
    assert (audit.document_id, audit.original_row_id, audit.snapshot["source_id"]) == (11137, link_id, source_id)


@pytest.mark.parametrize("link_fields,source_fields", [
    ({"review_status": "approved"}, {}),
    ({"review_status": "rejected"}, {}),
    ({"extraction_method": "manual"}, {}),
    ({"extraction_method": "llm"}, {}),
    ({"attribution_method": "manual"}, {}),
    ({}, {"domain": "example.org"}),
    ({}, {"description": "Reviewed source"}),
    ({}, {"source_type": "agency"}),
])
def test_protected_source_blocks_preview_and_delete(session, link_fields, source_fields):
    org = add_org(session, 1243)
    source = add_source(session, org, **source_fields)
    if link_fields:
        add_source_link(session, source, **link_fields)

    row = preview(session)["items"][0]
    assert (row["can_delete"], row["decision"], row["would_remove"]) == (False, "blocked", None)
    assert "protected_source" in row["reasons"]
    with pytest.raises(OrganizationInUseError) as error:
        delete_unused_organization(session, org)
    assert error.value.counts == {"information_source_id": 242}
    assert session.get(Organization, 1243) is org
    assert session.get(InformationSource, 242) is source


def test_delete_disposable_source_includes_alias_count(session):
    org = add_org(session, 403)
    source = add_source(session, org)
    session.add(InformationSourceAlias(source_id=source.id, alias="Observed name"))
    session.flush()
    row = preview(session)["items"][0]
    assert row["decision"] == "review"
    assert row["would_remove"]["information_source_aliases"] == 1
    assert "information_source_aliases" in row["reasons"]
    assert delete_unused_organization(session, org)["information_source_aliases"] == 1
    assert session.scalar(select(InformationSourceAlias.id)) is None


def test_document_and_event_links_are_blocked(session):
    event_org = add_org(session, 1243)
    linked_org = add_org(session, 3127, "FIMI")
    session.add_all([
        GeoEventOrganization(organization_id=event_org.id, event_id=3, role="actor"),
        DocumentOrganization(organization_id=linked_org.id, document_id=11423),
    ])
    session.flush()
    row, = preview(session)["items"]
    assert (row["id"], row["can_delete"], row["reasons"][0]) == (event_org.id, False, "events")
    for org, counts in ((event_org, {"events": 1}), (linked_org, {"documents": 1})):
        with pytest.raises(OrganizationInUseError) as error:
            delete_unused_organization(session, org)
        assert error.value.counts == counts


def test_rejected_relations_and_human_data_require_review(session):
    org = add_org(session, 3127, "FIMI", description="Manually reviewed")
    add_org(session, 1, "Other")
    session.add_all([
        OrganizationIdentifier(organization_id=org.id, country_code="PL", identifier_type="krs", value="0000000001"),
        OrganizationAlias(organization_id=org.id, alias="FIMI", normalized_alias="fimi",
                          alias_kind="manual", created_by="manual"),
        EntityRelation(subject_organization_id=1, object_organization_id=org.id,
                       relation="partner", status="rejected", detection_method="manual"),
        OrganizationRelation(organization_id=1, related_organization_id=org.id,
                             subject_name="FIMI", subject_key="fimi", role="partner", source="manual"),
    ])
    add_correction(session, org, "organization_entity_correction", {"decision": "entity_to_product"}, doc_id=11423)

    row = preview(session, offset=1)["items"][0]
    assert (row["can_delete"], row["decision"]) == (True, "review")
    assert set(row["reasons"]) == {
        "registry_details", "identifiers", "curated_aliases", "other_relations", "related_organization_links",
    }
    assert row["would_remove"]["identifiers"] == 1
    assert row["would_remove"]["entity_relations"] == 1
    assert row["would_unlink"] == {"related_organization_links": 1}


def test_country_cannot_be_deleted(session):
    org = add_org(session, 5, "Polska", organization_type="country")
    row = preview(session)["items"][0]
    assert row["decision"] == "blocked"
    assert "country" in row["reasons"]
    with pytest.raises(OrganizationInUseError, match="typ country"):
        delete_unused_organization(session, org)


def test_historical_correction_requires_matching_document_and_original_entity_id(session):
    org = add_org(session, 3127, "FIMI")
    add_correction(session, org, "entity_editor_delete", {"document_entity_id": 90}, doc_id=11423)
    session.add(EntityReviewDecision(document_id=11423, document_entity_id=91,
                                    entity_type="orgName", entity_text="FIMI", decision="deleted"))
    session.flush()
    assert preview(session)["items"][0]["reasons"] == ["no_confirmed_correction"]

    session.add(EntityReviewDecision(document_id=11423, document_entity_id=90,
                                    entity_type="orgName", entity_text="FIMI", decision="deleted"))
    session.flush()
    row = preview(session)["items"][0]
    assert row["decision"] == "recommended"
    assert row["correction"] == {"document_id": 11423, "decision": "deleted"}


def test_live_variant_requires_review_and_postgresql_query_expands_variants(session):
    org = add_org(session, 3127, "FIMI")
    session.add(OrganizationAlias(organization_id=org.id, alias="FIMI alias", normalized_alias="fimi alias"))
    add_correction(session, org, "organization_entity_correction", {"decision": "entity_to_product"}, doc_id=11423)
    with patch.object(cleanup, "_live_names", return_value={"fimi alias"}) as lookup:
        row = cleanup.cleanup_preview(session, offset=0, limit=25)["items"][0]
    lookup.assert_called_once_with(session, {"fimi", "fimi alias"})
    assert row["decision"] == "review"
    assert "live_name" in row["reasons"]

    with patch.object(session, "scalars", return_value=[]) as scalars:
        cleanup._live_names(session, {"fimi"})
    statement = str(scalars.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "FROM document_entities JOIN unnest(document_entities.variants)" in statement
    assert "document_source_relationships" in statement
