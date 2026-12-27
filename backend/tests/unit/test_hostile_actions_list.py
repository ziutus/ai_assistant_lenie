"""The /geopolitics "hostile actions" list (in-memory SQLite, fixtures of test_geopolitics_service)."""
# ruff: noqa: F811 - "session" is the imported pytest fixture

from library import geopolitics_service as svc
from tests.unit.test_geopolitics_service import session  # noqa: F401 - pytest fixture

QUOTE = "Opozycjonista uciekł do USA po wyborach w Brazylii."


def _action(session, actor, target, detection_method="rule"):
    event, _ = svc.create_event(
        session,
        title=f"Cyberataki: {actor} → {target}",
        participants=[(actor, "actor"), (target, "target")],
        source={"document_id": 1, "quote": QUOTE},
        detection_method=detection_method,
    )
    session.commit()
    return event


def test_lists_rule_events_with_roles_sources_and_assessment(session):
    event = _action(session, "brazylia", "turcja")
    _action(session, "turcja", "kosowo", detection_method="manual")
    svc.propose_assessment(
        session, from_country="brazylia", to_country="turcja", axis="security", score=-1,
        valid_from="2026-03-10", event_ids=[event.id], detection_method="rule",
    )
    session.commit()

    items, total = svc.list_hostile_actions(session)

    assert total == 1
    (item,) = items
    assert item["action"] == "Cyberataki"
    assert [c["slug"] for c in item["actors"]] == ["brazylia"]
    assert [c["slug"] for c in item["targets"]] == ["turcja"]
    assert item["sources"][0]["document_id"] == 1
    assert item["sources"][0]["document_title"] == "t"
    assert [(a["status"], a["score"]) for a in item["assessments"]] == [("proposed", -1)]


def test_country_filter_matches_actor_or_target_and_pages(session):
    _action(session, "brazylia", "turcja")
    _action(session, "kosowo", "brazylia")
    _action(session, "turcja", "kosowo")
    brazil = svc.resolve_country(session, "brazylia").id

    items, total = svc.list_hostile_actions(session, country_id=brazil, limit=1, offset=1)

    assert total == 2
    assert [i["title"] for i in items] == ["Cyberataki: brazylia → turcja"]


def test_proposals_can_be_limited_to_one_document(session):
    event = _action(session, "brazylia", "turcja")
    svc.propose_assessment(
        session, from_country="brazylia", to_country="turcja", axis="security", score=-1,
        valid_from="2026-03-10", event_ids=[event.id], detection_method="rule",
    )
    session.commit()

    assert len(svc.list_proposals(session, document_id=1)) == 1
    assert svc.list_proposals(session, document_id=2) == []
