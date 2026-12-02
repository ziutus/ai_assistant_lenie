"""Relation graph around one organization: depth, country leaves, node limit."""

from sqlalchemy import text

from library import entity_relations_service as svc
from library.db.models import OrganizationCountry
from library.organization_relations_graph import build_organization_graph
from tests.unit.test_entity_relations import O1, O2, session  # noqa: F401  (session is a fixture)


def _chain(db):
    """Gabinet (2) is part of Ministerstwo (1); Wydzial (3) is part of Gabinet."""
    db.execute(text("INSERT INTO organizations (id, canonical_name) VALUES (3, 'Wydzial')"))
    svc.upsert_relation(db, O2, "czesc_organizacji", O1)
    svc.upsert_relation(db, {"type": "organization", "id": 3}, "czesc_organizacji", O2)
    db.add(OrganizationCountry(organization_id=1, country_slug="polska", relation="based_in"))
    db.flush()


def test_depth_one_shows_direct_neighbours_only(session):  # noqa: F811
    _chain(session)
    graph = build_organization_graph(session, 1, depth=1)
    assert {n["id"] for n in graph["nodes"]} == {"organization:1", "organization:2", "country:polska"}
    assert any(e["type"] == "jest częścią" and e["source"] == "organization:2" and e["target"] == "organization:1"
               for e in graph["edges"])
    assert graph["truncated"] is False


def test_depth_two_reaches_the_unit_of_a_unit(session):  # noqa: F811
    _chain(session)
    ids = {n["id"] for n in build_organization_graph(session, 1, depth=2)["nodes"]}
    assert "organization:3" in ids


def test_node_limit_truncates(session):  # noqa: F811
    _chain(session)
    graph = build_organization_graph(session, 1, depth=2, max_nodes=2)
    assert len(graph["nodes"]) == 2 and graph["truncated"] is True
