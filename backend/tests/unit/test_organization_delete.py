"""Deleting an organization nothing depends on (orphans 1152 / 1188 left after doc #10872 fixes)."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library.db.models import (  # noqa: E402
    DocumentInformationSource, DocumentRelationshipRemoval, InformationSource, InformationSourceAlias,
    Organization, OrganizationIdentifier,
)
from library.organization_registry import OrganizationInUseError, delete_unused_organization  # noqa: E402


def scalar_result(value):
    result = MagicMock()
    result.scalar.return_value = value
    return result


def session_with(documents=0, source=None, links=(), aliases=0, countries=0, ambiguous=0):
    from sqlalchemy.orm.evaluator import _EvaluatorCompiler

    session = MagicMock()
    session.scalar.side_effect = [None, None, source, 0]  # lock, entity relations, source, legacy relations
    counts = iter([documents, aliases, countries, ambiguous])

    def execute(statement):
        if statement.column_descriptions[0]["entity"] is DocumentInformationSource:
            is_removable = _EvaluatorCompiler().process(statement.column_descriptions[1]["expr"])
            result = MagicMock()
            result.all.return_value = [(link, is_removable(link)) for link in links]
            return result
        return scalar_result(next(counts))

    session.execute.side_effect = execute
    return session


def test_unused_organization_is_deleted_and_removed_counts_are_reported():
    organization = Organization(id=1152, canonical_name="Departamentu Obrony na Departament Wojny")
    session = session_with(aliases=2, countries=1, ambiguous=0)

    assert delete_unused_organization(session, organization) == {
        "aliases": 2, "countries": 1, "ambiguous_aliases": 0, "identifiers": 0, "relations": 0,
        "information_sources": 0, "document_information_sources": 0, "information_source_aliases": 0,
    }
    session.delete.assert_called_once_with(organization)


def test_explicit_delete_reports_human_entered_identifiers():
    organization = Organization(id=9, canonical_name="One", identifiers=[
        OrganizationIdentifier(country_code="PL", identifier_type="krs", value="0000000001")])
    session = session_with()
    assert delete_unused_organization(session, organization)["identifiers"] == 1
    session.delete.assert_called_once_with(organization)


def test_organization_linked_to_documents_is_refused():
    organization = Organization(id=9, canonical_name="NATO")
    session = session_with(documents=3)

    with pytest.raises(OrganizationInUseError) as error:
        delete_unused_organization(session, organization)
    assert error.value.counts == {"documents": 3}
    session.delete.assert_not_called()


def source_link(link_id, document_id, **overrides):
    return DocumentInformationSource(id=link_id, document_id=document_id, source_id=311,
                                     **({"extraction_method": "ner_context_rule", "review_status": "auto_accepted",
                                         "raw_mention": "Vans", "role": "cited"} | overrides))


@pytest.mark.parametrize("links", [[], [source_link(1, 11274), source_link(2, 11275, review_status="needs_review")]])
def test_delete_removes_disposable_source_aliases_and_audits_each_document_link(links):
    organization = Organization(id=403, canonical_name="Vans")
    source = InformationSource(id=311, organization_id=403, canonical_name="Vans", source_type="organization",
                               aliases=[InformationSourceAlias(alias="Vans Inc.")])
    session = session_with(source=source, links=links)

    removed = delete_unused_organization(session, organization)

    assert removed["information_sources"] == 1
    assert removed["information_source_aliases"] == 1
    assert removed["document_information_sources"] == len(links)
    assert [call.args[0] for call in session.delete.call_args_list] == [*links, source, organization]
    audit = [call.args[0] for call in session.add.call_args_list]
    assert all(isinstance(row, DocumentRelationshipRemoval) for row in audit)
    assert [(row.document_id, row.original_row_id, row.removal_reason) for row in audit] == [
        (link.document_id, link.id, "organization_delete") for link in links
    ]


@pytest.mark.parametrize("link_overrides,source_overrides", [
    ({"review_status": "approved"}, {}),
    ({"review_status": "rejected"}, {}),
    ({"extraction_method": "manual"}, {}),
    ({"extraction_method": "llm"}, {}),
    ({"attribution_method": "manual"}, {}),
    ({}, {"domain": "example.org"}),
    ({}, {"description": "Reviewed source"}),
    ({}, {"source_type": "agency"}),
])
def test_in_use_source_blocks_all_deletions(link_overrides, source_overrides):
    organization = Organization(id=403, canonical_name="Vans")
    source = InformationSource(id=311, organization_id=403, canonical_name="Vans", **source_overrides)
    links = [source_link(1, 11274), source_link(2, 11275, **link_overrides)] if link_overrides else []
    session = session_with(source=source, links=links)

    with pytest.raises(OrganizationInUseError) as error:
        delete_unused_organization(session, organization)
    assert error.value.counts == {"information_source_id": 311}
    session.delete.assert_not_called()
    session.add.assert_not_called()


def test_country_organization_is_never_deleted():
    organization = Organization(id=5, canonical_name="Polska", organization_type="country")
    session = MagicMock()

    with pytest.raises(OrganizationInUseError, match="państwo"):
        delete_unused_organization(session, organization)
    session.execute.assert_not_called()
    session.delete.assert_not_called()
