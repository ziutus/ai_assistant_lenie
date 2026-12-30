"""World-events registry (ADR-034): events without country or date, aliases, participants of three kinds,
named-event mention decisions, direct vs context evidence. In-memory SQLite; what SQLite cannot check (partial
unique index, trigram search, foreign-key enforcement) was verified on PostgreSQL when the migration was written.
"""

import importlib.util
import pathlib

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

from flask import Flask
from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from library import geo_event_kind_store as kind_store
from library import geopolitics_routes as geo_routes
from library import geopolitics_service as svc
from library import world_events_routes as we_routes
from library import world_events_service as world
from library.db.models import (
    Country,
    CountryRelationAssessment,
    CountryRelationEvidence,
    GeoEvent,
    GeoEventKind,
    GeoEventMentionLink,
)
from tests.unit.geo_sqlite_support import (
    add_document_event,
    add_event_mention,
    add_organization,
    add_person,
    create_schema,
    make_engine,
)


class _StubBase(DeclarativeBase):
    pass


class StubDocument(_StubBase):
    __tablename__ = "stub_documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(100), default="t")
    text_md: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str | None] = mapped_column(Text)


@pytest.fixture
def session(monkeypatch):
    engine = make_engine()
    create_schema(engine)
    _StubBase.metadata.create_all(engine)
    monkeypatch.setattr(svc, "Document", StubDocument)
    monkeypatch.setattr(world, "Document", StubDocument)
    s = sessionmaker(bind=engine)()
    for slug, name, code in [
        ("brazylia", "Brazylia", "BRA"),
        ("stany-zjednoczone", "Stany Zjednoczone", "USA"),
        ("izrael", "Izrael", "ISR"),
    ]:
        s.add(Country(slug=slug, name_pl=name, iso3=code, map_code=code))
    for doc_id in (1, 2, 3, 4):
        s.add(StubDocument(id=doc_id, title=f"Dokument {doc_id}", text_md="x",
                           text=("Wstęp bez tytułu.\n\n## Pierwszy\nTrump skrytykował\nUkrainę w tym dniu.\n\n"
                                 "## Drugi\nDruga część tekstu.\n") if doc_id == 1 else None))
    add_organization(s, 1, "WHO")
    add_organization(s, 2, "CrowdStrike")
    add_organization(s, 3, "Meta")
    add_organization(s, 4, "Meta")
    add_person(s, 1, "Donald Tusk")
    s.commit()
    yield s
    s.close()


@pytest.fixture
def client(session, monkeypatch):
    monkeypatch.setattr(geo_routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(we_routes, "get_scoped_session", lambda: session)
    app = Flask(__name__)
    app.register_blueprint(geo_routes.bp)
    app.register_blueprint(we_routes.bp)
    return app.test_client()


def make(session, title, **kw):
    event, created = svc.create_event(session, title=title, **kw)
    session.commit()
    return event


# --- names ----------------------------------------------------------------------------------------------------


def test_name_key_keeps_accents_and_search_key_folds_them():
    assert svc.name_key("  Wybory   w  ŁODZI ") == "wybory w łodzi"
    assert svc.name_key("Wybory w Łodzi") != svc.name_key("Wybory w Lodzi")
    assert svc.search_key("Wybory w Łodzi!") == svc.search_key("wybory w lodzi") == "wybory w lodzi"
    assert svc.name_key("é") == svc.name_key("é")  # NFC


def test_dictionaries_match_the_migration_seed():
    path = (
        pathlib.Path(__file__).resolve().parents[2] / "alembic" / "versions" / "c7e2b5a9d814_world_events_registry.py"
    )
    spec = importlib.util.spec_from_file_location("registry_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    later = importlib.util.spec_from_file_location(
        "kind_order_migration", path.with_name("e5b8d2f6a173_event_kind_terror_attack.py")
    )
    later_module = importlib.util.module_from_spec(later)
    later.loader.exec_module(later_module)
    # The code-side seed (an offline fallback only) must equal what the migrations put in the table.
    expected = {**dict(module._KINDS), "terror_attack": "Atak terrorystyczny"}
    assert {k.code: k.label for k in kind_store.SEED_KINDS} == expected
    assert {k.code: k.sort_order for k in kind_store.SEED_KINDS} == later_module._ORDER
    assert dict(module._ROLES) == world.ROLE_LABELS
    assert tuple(world.ROLE_LABELS) == svc.ROLES


def test_kinds_are_read_from_the_database_not_from_code(session):
    session.add(GeoEventKind(code="trial", label="Proces sądowy", sort_order=55))
    session.commit()
    assert "trial" not in [k.code for k in kind_store.SEED_KINDS]
    assert svc.validate_kind("trial", session) == "trial"
    assert [k.code for k in kind_store.list_kinds(session)].index("trial") == 5  # ordered by sort_order (55): after sanctions, before conflict
    with pytest.raises(svc.GeopoliticsError):
        svc.validate_kind("nonexistent", session)
    assert make(session, "Proces X", kind="trial").kind == "trial"


def test_adding_a_kind_over_http_needs_a_service_key(session, monkeypatch):
    monkeypatch.setattr(we_routes, "get_scoped_session", lambda: session)
    kind_store.bust_cache()
    app = Flask(__name__)
    app.register_blueprint(we_routes.bp)
    auth = {"kind": "user"}

    @app.before_request
    def _auth():
        from flask import g
        from types import SimpleNamespace

        g.auth = SimpleNamespace(kind=auth["kind"])

    http = app.test_client()
    body = {"code": "trial", "label": "Proces sądowy", "sort_order": 55}
    assert http.post("/geo_event_kinds", json=body).status_code == 403
    auth["kind"] = "service"
    assert http.post("/geo_event_kinds", json={"code": "Bad Code", "label": "x"}).status_code == 400
    assert http.post("/geo_event_kinds", json=body).status_code == 201
    assert http.post("/geo_event_kinds", json=body).status_code == 409
    kinds = http.get("/geo_event_kinds").get_json()["kinds"]
    assert {"code": "trial", "label": "Proces sądowy", "sort_order": 55} in kinds


# --- events without country, without date ----------------------------------------------------------------------


def test_an_event_needs_neither_a_country_nor_a_date(session):
    event = make(session, "Awaria CrowdStrike", kind="outage")
    data = svc.event_to_dict(event)
    assert data["participants"] == [] and data["event_date"] is None and data["date_precision"] == "unknown"
    assert data["kind"] == "outage" and [a["alias"] for a in data["aliases"]] == ["Awaria CrowdStrike"]


def test_dates_are_validated(session):
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", event_date_end="2026-01-01")  # an end needs a start
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", event_date="2026-02-01", event_date_end="2026-01-01")
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", event_date="2026-02-01", event_date_end="2026-03-01", is_ongoing=True)
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", kind="nonsense")
    ranged = make(session, "Wybory", event_date="2026-02", event_date_end="2026-03-15", kind="election")
    assert ranged.date_precision == "month" and ranged.end_date_precision == "day"
    ongoing = make(session, "Kampania", event_date="2026-01-01", is_ongoing=True)
    assert ongoing.is_ongoing and ongoing.event_date_end is None


def test_the_same_report_is_one_event_with_more_names(session):
    first = make(session, "Wybory w Izraelu", kind="election", participants=[("izrael", "location")])
    again, created = svc.create_event(
        session,
        title="wybory  w izraelu",
        kind="election",
        participants=[("izrael", "location")],
        aliases=["Wybory do Knesetu"],
    )
    session.commit()
    assert not created and again.id == first.id
    assert {a.alias for a in again.aliases} == {"Wybory w Izraelu", "Wybory do Knesetu"}
    assert session.query(GeoEvent).count() == 1


def test_an_undated_and_a_dated_event_with_one_title_are_different_events(session):
    undated = make(session, "Wybory w Polsce", participants=[("brazylia", "location")])
    dated = make(session, "Wybory w Polsce", event_date="2023-10-15", participants=[("brazylia", "location")])
    assert undated.id != dated.id


def test_two_analyses_racing_for_one_report_end_with_one_event(session, monkeypatch):
    winner = make(session, "Premiera modelu", kind="product_launch")
    real_scalar = session.scalar
    calls = {"n": 0}

    def blind_first_lookup(statement, *args, **kwargs):
        calls["n"] += 1
        return None if calls["n"] == 1 else real_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(session, "scalar", blind_first_lookup)
    loser, created = svc.create_event(session, title="Premiera modelu", kind="product_launch")
    assert not created and loser.id == winner.id
    session.commit()
    assert session.query(GeoEvent).count() == 1


# --- participants -----------------------------------------------------------------------------------------------


def test_participants_may_be_countries_organizations_and_persons(session):
    event = make(
        session,
        "Ogłoszenie pandemii",
        event_date="2020-03-11",
        kind="health",
        participants=[
            {"type": "organization", "ref": 1, "role": "actor"},
            {"type": "country", "ref": "brazylia", "role": "affected"},
            {"type": "person", "ref": "donald tusk", "role": "subject"},
            ("izrael", "affected"),
        ],
    )
    kinds = [(p["type"], p["role"]) for p in svc.event_to_dict(event)["participants"]]
    assert kinds == [("country", "affected"), ("country", "affected"), ("organization", "actor"), ("person", "subject")]
    organization = [p for p in svc.event_to_dict(event)["participants"] if p["type"] == "organization"][0]
    assert organization["organization"] == {"id": 1, "name": "WHO"}


def test_participant_references_are_checked(session):
    with pytest.raises(svc.GeopoliticsError) as unknown:
        svc.create_event(session, title="X", participants=[{"type": "organization", "ref": 999, "role": "actor"}])
    assert unknown.value.status == 404
    with pytest.raises(svc.GeopoliticsError) as ambiguous:
        svc.create_event(session, title="X", participants=[{"type": "organization", "ref": "Meta", "role": "actor"}])
    assert ambiguous.value.status == 409
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", participants=[{"type": "person", "ref": 1, "role": "location"}])
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", participants=[{"type": "planet", "ref": 1, "role": "actor"}])
    with pytest.raises(svc.GeopoliticsError):
        svc.create_event(session, title="X", participants=["brazylia"])


def test_participants_can_be_added_and_removed(session):
    event = make(session, "Szczyt")
    svc.add_participant(session, event, {"type": "country", "ref": "brazylia", "role": "host"})
    svc.add_participant(session, event, {"type": "organization", "ref": "who", "role": "organizer"})
    session.commit()
    assert len(svc.event_to_dict(event)["participants"]) == 2
    svc.remove_participant(session, event, "organization", 1, "organizer")
    session.commit()
    assert [p["type"] for p in svc.event_to_dict(event)["participants"]] == ["country"]
    with pytest.raises(svc.GeopoliticsError) as missing:
        svc.remove_participant(session, event, "organization", 1, "organizer")
    assert missing.value.status == 404


# --- editing, versions, aliases ----------------------------------------------------------------------------------


def test_editing_checks_the_version_and_keeps_the_old_title_as_a_name(session):
    event = make(session, "Wybory w Izraelu", participants=[("izrael", "location")])
    svc.update_event(session, event, expected_version=1, title="Wybory do Knesetu 2026", event_date="2026-11-03")
    session.commit()
    assert event.version == 2 and event.event_date.isoformat() == "2026-11-03"
    assert {a.alias for a in event.aliases} == {"Wybory w Izraelu", "Wybory do Knesetu 2026"}
    with pytest.raises(svc.GeopoliticsError) as stale:
        svc.update_event(session, event, expected_version=1, description="x")
    assert stale.value.status == 409
    svc.update_event(session, event, event_date="")
    assert event.event_date is None and event.date_precision == "unknown"
    with pytest.raises(svc.GeopoliticsError):
        svc.update_event(session, event, status="confirmed")


def test_aliases_are_unique_per_event_and_the_title_stays(session):
    event = make(session, "Wybory w Polsce")
    alias = svc.add_alias(session, event, "Polskie wybory")
    with pytest.raises(svc.GeopoliticsError) as duplicate:
        svc.add_alias(session, event, "polskie   WYBORY")
    assert duplicate.value.status == 409
    svc.remove_alias(session, event, alias.id)
    title_alias = next(a for a in event.aliases if a.alias == "Wybory w Polsce")
    with pytest.raises(svc.GeopoliticsError):
        svc.remove_alias(session, event, title_alias.id)


def test_the_same_alias_may_name_two_events(session):
    one = make(session, "Wybory parlamentarne w Polsce 2023", event_date="2023-10-15", aliases=["Wybory w Polsce"])
    two = make(session, "Wybory parlamentarne w Polsce 2027", event_date="2027-10-10", aliases=["Wybory w Polsce"])
    found = world.find_events_by_name(session, "wybory w polsce")
    assert {c["event"]["id"] for c in found} == {one.id, two.id} and all(c["reason"] == "alias" for c in found)


# --- listing ---------------------------------------------------------------------------------------------------


def test_listing_filters_and_orders_undated_events_last(session):
    make(session, "Wybory w Izraelu", event_date="2026-11-03", kind="election", participants=[("izrael", "location")])
    make(session, "Halving Bitcoina", kind="market")
    make(session, "Awaria CrowdStrike", event_date="2024-07-19", kind="outage")
    titles = lambda **kw: [e.title for e in svc.list_events(session, **kw)[0]]  # noqa: E731
    assert titles() == ["Wybory w Izraelu", "Awaria CrowdStrike", "Halving Bitcoina"]
    assert titles(with_countries=True) == ["Wybory w Izraelu"]
    assert titles(with_countries=False) == ["Awaria CrowdStrike", "Halving Bitcoina"]
    assert titles(undated=True) == ["Halving Bitcoina"]
    assert titles(kind="outage") == ["Awaria CrowdStrike"]
    assert titles(q="crowdstrike") == ["Awaria CrowdStrike"]
    assert titles(q="WYBORY w izraelu") == ["Wybory w Izraelu"]


def test_search_ignores_accents(session):
    make(session, "Wybory w Łodzi", event_date="2026-01-01")
    assert [e.title for e in svc.list_events(session, q="lodzi")[0]] == ["Wybory w Łodzi"]


def test_period_filter_matches_events_that_overlap_the_requested_year(session):
    make(session, "Wydarzenie wieloletnie", event_date="1869", event_date_end="1871")
    make(session, "Wydarzenie jednorazowe", event_date="1869")
    make(session, "Wydarzenie bez daty")
    assert [event.title for event in svc.list_events(session, year_from="1870", year_to="1870")[0]] == [
        "Wydarzenie wieloletnie",
    ]


# --- evidence: direct needs both countries, context is background -----------------------------------------------


def test_a_series_has_editions_and_an_edition_has_stages(session):
    series = make(session, "Szczyt G20", kind="summit", is_series=True)
    edition = make(session, "Szczyt G20 2026", kind="summit", event_date="2026-12-14", parent_id=series.id)
    stage = make(session, "Deklaracja szczytu", parent_id=edition.id)
    session.commit()

    data = svc.event_to_dict(edition)
    assert data["parent"] == {"id": series.id, "title": "Szczyt G20", "is_series": True}
    assert [c["id"] for c in data["children"]] == [stage.id]
    assert [e.id for e in svc.list_events(session, parent_id=series.id)[0]] == [edition.id]
    assert [e.id for e in svc.list_events(session, series=True)[0]] == [series.id]

    with pytest.raises(svc.GeopoliticsError, match="levels"):
        make(session, "Za głęboko", parent_id=stage.id)
    with pytest.raises(svc.GeopoliticsError, match="part of itself"):
        svc.update_event(session, edition, parent_id=stage.id)
    with pytest.raises(svc.GeopoliticsError, match="series cannot"):
        svc.update_event(session, edition, is_series=True)
    with pytest.raises(svc.GeopoliticsError, match="not found"):
        make(session, "Sierota", parent_id=999)

    svc.update_event(session, edition, parent_id=None)
    session.commit()
    assert edition.parent_id is None and series.children == []


def _pair(**kw):
    return dict(
        from_country="brazylia",
        to_country="stany-zjednoczone",
        axis="political",
        score=-1,
        valid_from="2026-03-10",
        **kw,
    )


def test_direct_evidence_must_name_both_countries(session):
    both = make(
        session,
        "Sankcje",
        event_date="2026-03-10",
        participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")],
    )
    only_one = make(session, "Wybory w Brazylii", event_date="2026-03-01", participants=[("brazylia", "location")])
    none = make(session, "Awaria", event_date="2026-03-02")
    row = svc.create_assessment(session, event_ids=[both.id], **_pair())
    assert [(e.event_id, e.evidence_kind) for e in row.evidence] == [(both.id, "direct")]
    for event in (only_one, none):
        with pytest.raises(svc.GeopoliticsError) as exc:
            svc.create_assessment(session, event_ids=[event.id], **_pair())
        assert exc.value.status == 400 and "context" in exc.value.message


def test_context_events_need_a_rationale_and_never_justify_the_score(session):
    both = make(
        session,
        "Sankcje",
        event_date="2026-03-10",
        participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")],
    )
    context = make(session, "Wybory w Brazylii", event_date="2026-03-01", participants=[("brazylia", "location")])
    with pytest.raises(svc.GeopoliticsError):
        svc.create_assessment(session, event_ids=[both.id], context_event_ids=[context.id], **_pair())
    row = svc.create_assessment(
        session,
        event_ids=[both.id],
        context_event_ids=[context.id, both.id],
        rationale="Nowy rząd, nowa polityka wobec USA.",
        **_pair(),
    )
    session.commit()
    assert sorted((e.event_id, e.evidence_kind) for e in row.evidence) == sorted(
        [(both.id, "direct"), (context.id, "context")]
    )
    dumped = svc.assessment_to_dict(row, with_evidence=True)["evidence"]
    assert {(e["event"]["id"], e["kind"]) for e in dumped} == {(both.id, "direct"), (context.id, "context")}


def test_only_direct_evidence_counts_for_confidence(session):
    both = make(
        session,
        "Sankcje",
        event_date="2026-03-10",
        participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")],
    )
    context = make(session, "Wybory w Brazylii", event_date="2026-03-01", participants=[("brazylia", "location")])
    svc.add_participant  # noqa: B018 - keeps the import used when the test is skipped
    for event, document in ((both, 1), (context, 2)):
        svc._add_source(session, event, {"document_id": document, "quote": f"cytat {document}"})
    row = svc.create_assessment(
        session, event_ids=[both.id], context_event_ids=[context.id], rationale="tło", confidence=0.95, **_pair()
    )
    assert float(row.confidence) == svc.SINGLE_EVENT_CONFIDENCE_CAP  # the context event's document is not independent


def test_a_repeated_proposal_adds_direct_and_context_evidence(session):
    both = make(
        session,
        "Sankcje",
        event_date="2026-03-10",
        participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")],
    )
    more = make(
        session, "Cła", event_date="2026-03-10", participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")]
    )
    context = make(session, "Wybory w Brazylii", event_date="2026-03-01", participants=[("brazylia", "location")])
    first, created = svc.propose_assessment(session, event_ids=[both.id], **_pair())
    again, created_again = svc.propose_assessment(
        session, event_ids=[more.id], context_event_ids=[context.id], **_pair()
    )
    assert created and not created_again and again.id == first.id
    assert sorted(e.evidence_kind for e in again.evidence) == ["context", "direct", "direct"]
    with pytest.raises(svc.GeopoliticsError):
        svc.propose_assessment(session, event_ids=[context.id], **_pair())


def test_a_country_that_confirmed_direct_evidence_relies_on_cannot_be_removed(session):
    both = make(
        session,
        "Sankcje",
        event_date="2026-03-10",
        participants=[("brazylia", "target"), ("stany-zjednoczone", "actor")],
    )
    row = svc.create_assessment(session, event_ids=[both.id], status="confirmed", **_pair())
    session.commit()
    brazil = session.query(Country).filter_by(slug="brazylia").one()
    with pytest.raises(svc.GeopoliticsError) as exc:
        svc.remove_participant(session, both, "country", brazil.id, "target")
    assert exc.value.status == 409 and row.status == "confirmed"


# --- named-event mentions ---------------------------------------------------------------------------------------


@pytest.fixture
def mentions(session):
    add_event_mention(session, 1, 1, "Wybory w Izraelu", "Przedterminowe wybory.", 3)
    add_event_mention(session, 2, 2, "wybory w izraelu", None, 2)
    add_event_mention(session, 3, 3, "Galanbard 2026", None, 1)
    add_event_mention(session, 4, 4, "Wybory w Polsce", None, 1)
    session.commit()
    return session


def test_mentions_are_grouped_by_normalized_name_across_documents(mentions):
    groups, total = world.unlinked_mentions(mentions)
    assert total == 3
    israel = next(g for g in groups if g["name_key"] == "wybory w izraelu")
    assert (
        israel["mentions"] == 5 and israel["document_count"] == 2 and israel["description"] == "Przedterminowe wybory."
    )
    assert [g["name_key"] for g in groups] == ["galanbard 2026", "wybory w izraelu", "wybory w polsce"]
    assert [g["name_key"] for g in world.unlinked_mentions(mentions, q="IZRAELU")[0]] == ["wybory w izraelu"]
    assert world.unlinked_mentions(mentions, limit=1, offset=1)[0][0]["name_key"] == "wybory w izraelu"


def test_a_known_alias_is_suggested_but_never_linked_on_its_own(mentions):
    event = make(mentions, "Wybory do Knesetu 2026", aliases=["Wybory w Izraelu"], kind="election")
    israel = next(g for g in world.unlinked_mentions(mentions)[0] if g["name_key"] == "wybory w izraelu")
    assert [(s["event"]["id"], s["reason"]) for s in israel["suggestions"]] == [(event.id, "alias")]
    assert mentions.query(GeoEventMentionLink).count() == 0


def test_linking_a_name_links_every_document_and_teaches_the_alias(mentions):
    event = make(mentions, "Wybory do Knesetu 2026", kind="election")
    assert world.link_mentions(mentions, "Wybory w Izraelu", event.id, user_id=7) == 2
    mentions.commit()
    assert "wybory w izraelu" in {a.name_key for a in event.aliases}
    assert "wybory w izraelu" not in [g["name_key"] for g in world.unlinked_mentions(mentions)[0]]
    assert world.link_mentions(mentions, "Wybory w Izraelu", event.id) == 2  # idempotent
    assert mentions.query(GeoEventMentionLink).count() == 2
    index, _ = world.world_events_index(mentions)
    row = next(item for item in index if item["id"] == event.id)
    assert row["document_count"] == 2 and row["mention_names"] == ["Wybory w Izraelu", "wybory w izraelu"]
    assert {d["id"]: d["via"] for d in row["documents"]} == {1: "mention", 2: "mention"}


def test_linking_can_be_narrowed_to_some_documents_and_undone(mentions):
    event = make(mentions, "Wybory do Knesetu 2026")
    assert world.link_mentions(mentions, "Wybory w Izraelu", event.id, document_ids=[1]) == 1
    groups = world.unlinked_mentions(mentions)[0]
    israel = next(g for g in groups if g["name_key"] == "wybory w izraelu")
    assert [d["id"] for d in israel["documents"]] == [2]
    assert world.unlink_mentions(mentions, "Wybory w Izraelu", event.id) == 1
    assert (
        next(g for g in world.unlinked_mentions(mentions)[0] if g["name_key"] == "wybory w izraelu")["document_count"]
        == 2
    )
    with pytest.raises(svc.GeopoliticsError) as exc:
        world.unlink_mentions(mentions, "Wybory w Izraelu", event.id)
    assert exc.value.status == 404


def test_a_rejected_suggestion_is_not_made_again_but_others_are(mentions):
    wrong = make(mentions, "Wybory w Izraelu 2022", aliases=["Wybory w Izraelu"], event_date="2022-11-01")
    right = make(mentions, "Wybory w Izraelu 2026", aliases=["Wybory w Izraelu"], event_date="2026-11-03")
    world.reject_suggestion(mentions, "Wybory w Izraelu", wrong.id)
    mentions.commit()
    israel = next(g for g in world.unlinked_mentions(mentions)[0] if g["name_key"] == "wybory w izraelu")
    assert [s["event"]["id"] for s in israel["suggestions"]] == [right.id]
    assert israel["document_count"] == 2  # a rejection links nothing
    world.link_mentions(mentions, "Wybory w Izraelu", right.id)
    world.reject_suggestion(mentions, "Wybory w Izraelu", right.id)  # a confirmed link survives a later rejection
    assert mentions.query(GeoEventMentionLink).filter_by(event_id=right.id, status="confirmed").count() == 2


def test_the_reader_can_create_an_event_from_a_mention(mentions):
    event, created, linked = world.create_event_from_mention(mentions, "wybory w izraelu", kind="election", user_id=3)
    mentions.commit()
    assert created and linked == 2 and event.status == "confirmed" and event.kind == "election"
    assert event.title == "Wybory w Izraelu" and event.event_date is None
    again, created_again, _ = world.create_event_from_mention(mentions, "Wybory w Izraelu", kind="election")
    assert not created_again and again.id == event.id
    with pytest.raises(svc.GeopoliticsError) as exc:
        world.create_event_from_mention(mentions, "Nie ma takiego")
    assert exc.value.status == 404


def test_a_trigram_search_is_only_attempted_on_postgresql(mentions):
    make(mentions, "Wybory w Izraelu 2026", event_date="2026-11-03")
    assert world.find_events_by_name(mentions, "Wybory w Izraelu 2026")[0]["reason"] == "alias"
    assert world.find_events_by_name(mentions, "wybory izrael")[0:1] == []  # SQLite: no similarity()


# --- the timeline of one document ---------------------------------------------------------------------------------


def test_a_timeline_entry_becomes_an_event_with_its_source(session):
    add_document_event(session, 10, 1, "Bank centralny podniósł stopy o 25 punktów bazowych.", "2026-03-10")
    add_document_event(session, 11, 2, "Upadek imperium.", "0476-09-04", precision="era")
    session.commit()
    event, created = world.promote_document_event(session, 10, kind="market", user_id=2)
    session.commit()
    assert created and event.event_date.isoformat() == "2026-03-10" and event.kind == "market"
    assert event.status == "proposed" and event.title.startswith("Bank centralny")
    assert (event.sources[0].document_id, event.sources[0].document_event_id) == (1, 10)
    vague, _ = world.promote_document_event(session, 11)
    assert vague.event_date is None and vague.date_precision == "unknown" and "Data w tekście" in vague.description


def test_a_promoted_timeline_entry_takes_the_participants_it_is_given(session):
    add_document_event(session, 10, 1, "Izrael i Brazylia zerwały rozmowy.", "2026-03-10")
    session.commit()
    event, created = world.promote_document_event(
        session,
        10,
        participants=[
            {"type": "country", "ref": "izrael", "role": "actor"},
            {"type": "person", "ref": "donald tusk", "role": "subject"},
        ],
    )
    session.commit()
    assert created
    assert [(p["type"], p["role"]) for p in svc.event_to_dict(event)["participants"]] == [
        ("country", "actor"),
        ("person", "subject"),
    ]


def test_a_timeline_entry_can_back_an_existing_event_from_another_document(session):
    event = make(session, "Podwyżka stóp", event_date="2026-03-10")
    add_document_event(session, 10, 2, "Bank podniósł stopy.", "2026-03-10")
    session.commit()
    same, created = world.promote_document_event(session, 10, event_id=event.id)
    session.commit()
    assert not created and same.id == event.id and [s.document_id for s in same.sources] == [2]
    with pytest.raises(svc.GeopoliticsError) as exc:
        world.promote_document_event(session, 999)
    assert exc.value.status == 404
    with pytest.raises(svc.GeopoliticsError):
        svc._add_source(session, event, {"document_id": 1, "quote": "x", "document_event_id": 10})  # belongs to doc 2


# --- HTTP -----------------------------------------------------------------------------------------------------------


def test_dictionaries_over_http(client):
    kinds = client.get("/geo_event_kinds").get_json()["kinds"]
    assert {"code": "election", "label": "Wybory", "sort_order": 10} in kinds and len(kinds) == 17
    assert {"code": "terror_attack", "label": "Atak terrorystyczny", "sort_order": 65} in kinds
    assert {"code": "host", "label": "gospodarz"} in client.get("/geo_event_roles").get_json()["roles"]


def test_creating_and_editing_an_event_over_http(client):
    body = {
        "title": "Ogłoszenie pandemii",
        "kind": "health",
        "event_date": "2020-03-11",
        "aliases": ["Pandemia COVID-19"],
        "participants": [{"type": "organization", "ref": 1, "role": "actor"}],
    }
    created = client.post("/geo_events", json=body)
    assert created.status_code == 201
    event = created.get_json()["event"]
    assert event["participants"][0]["organization"]["name"] == "WHO" and len(event["aliases"]) == 2
    assert client.post("/geo_events", json=body).status_code == 200  # same report

    edited = client.patch(
        f"/geo_events/{event['id']}", json={"description": "WHO ogłosiła pandemię.", "expected_version": 1}
    )
    assert edited.status_code == 200 and edited.get_json()["event"]["version"] == 2
    stale = client.patch(f"/geo_events/{event['id']}", json={"description": "x", "expected_version": 1})
    assert stale.status_code == 409
    assert client.patch(f"/geo_events/{event['id']}", json={}).status_code == 400
    assert (
        client.patch(f"/geo_events/{event['id']}", json={"status": "confirmed"}).get_json()["event"]["status"]
        == "confirmed"
    )
    assert client.get(f"/geo_events/{event['id']}").get_json()["event"]["title"] == "Ogłoszenie pandemii"
    assert client.get("/geo_events/9999").status_code == 404
    assert client.post("/geo_events", json={"title": "x", "participants": "WHO"}).status_code == 400
    assert client.post("/geo_events", json={"title": "x", "aliases": [1]}).status_code == 400


def test_aliases_and_participants_over_http(client):
    event = client.post("/geo_events", json={"title": "Szczyt"}).get_json()["event"]
    url = f"/geo_events/{event['id']}"
    added = client.post(f"{url}/aliases", json={"alias": "Szczyt G20"})
    assert added.status_code == 201
    alias_id = [a["id"] for a in added.get_json()["event"]["aliases"] if a["alias"] == "Szczyt G20"][0]
    assert client.post(f"{url}/aliases", json={"alias": "szczyt g20"}).status_code == 409
    assert client.delete(f"{url}/aliases/{alias_id}").status_code == 200
    assert client.delete(f"{url}/aliases/{alias_id}").status_code == 404

    joined = client.post(f"{url}/participants", json={"type": "country", "ref": "brazylia", "role": "host"})
    assert joined.status_code == 201 and joined.get_json()["event"]["participants"][0]["role"] == "host"
    assert client.post(f"{url}/participants", json={"type": "person", "ref": 1, "role": "location"}).status_code == 400
    brazil_id = joined.get_json()["event"]["participants"][0]["country"]["id"]
    assert (
        client.delete(f"{url}/participants", json={"type": "country", "id": brazil_id, "role": "host"}).status_code
        == 200
    )
    assert (
        client.delete(f"{url}/participants", json={"type": "country", "id": brazil_id, "role": "host"}).status_code
        == 404
    )
    assert client.delete(f"{url}/participants", json={"type": "country", "role": "host"}).status_code == 400


def test_filters_over_http(client):
    client.post("/geo_events", json={"title": "Halving Bitcoina", "kind": "market"})
    client.post(
        "/geo_events",
        json={
            "title": "Wybory w Izraelu",
            "kind": "election",
            "event_date": "2026-11-03",
            "participants": [{"type": "country", "ref": "izrael", "role": "location"}],
        },
    )
    titles = lambda query: [e["title"] for e in client.get(f"/geo_events?{query}").get_json()["events"]]  # noqa: E731
    assert titles("with_countries=1") == ["Wybory w Izraelu"] and titles("undated=1") == ["Halving Bitcoina"]
    assert titles("kind=market") == ["Halving Bitcoina"] and titles("q=halving") == ["Halving Bitcoina"]
    assert client.get("/geo_events?kind=nonsense").status_code == 400


def test_world_events_index_filters_by_country_and_status(client):
    client.post("/geo_events", json={"title": "Halving Bitcoina", "kind": "market"})
    client.post(
        "/geo_events",
        json={
            "title": "Wybory w Izraelu",
            "kind": "election",
            "participants": [{"type": "country", "ref": "izrael", "role": "location"}],
        },
    )
    titles = lambda query: [e["title"] for e in client.get(f"/world_events?{query}").get_json()["events"]]  # noqa: E731
    assert titles("country=izrael") == ["Wybory w Izraelu"]
    assert client.get("/world_events?country=nie-ma-takiego-kraju").status_code in (400, 404)
    assert sorted(titles("status=proposed") + titles("status=confirmed")) == sorted(titles(""))
    assert client.get("/world_events?status=nonsense").status_code == 400


def test_world_events_and_geo_events_filter_by_id(client):
    first = client.post("/geo_events", json={"title": "Halving Bitcoina", "kind": "market"}).get_json()["event"]["id"]
    second = client.post("/geo_events", json={"title": "Wybory w Izraelu", "kind": "election"}).get_json()["event"]["id"]
    for path in ("/world_events", "/geo_events"):
        body = client.get(f"{path}?id={second}").get_json()
        assert body["total"] == 1 and [e["id"] for e in body["events"]] == [second]
        assert client.get(f"{path}?id=999999").get_json()["total"] == 0
        # a malformed id does not narrow the list (same as the other numeric filters)
        assert client.get(f"{path}?id=abc").get_json()["total"] == 2
    assert first != second


def test_a_source_is_anchored_to_its_chapter_and_offset(session):
    event = make(session, "Krytyka Ukrainy")
    # the quote is stored with normalized whitespace, the text keeps its line break; case is ignored
    row = svc._add_source(session, event, {"document_id": 1, "quote": "trump skrytykował Ukrainę w tym dniu."})
    assert (row.chapter_position, row.char_offset) == (1, StubDocument_text(1).index("Trump"))
    second = svc._add_source(session, event, {"document_id": 1, "quote": "Druga część tekstu."})
    assert second.chapter_position == 2
    preamble = svc._add_source(session, event, {"document_id": 1, "quote": "Wstęp bez tytułu."})
    assert (preamble.chapter_position, preamble.char_offset) == (0, 0)
    # a quote that is not in the text (or a document without text) stays unanchored, never guessed
    missing = svc._add_source(session, event, {"document_id": 1, "quote": "nie ma tego w tekście"})
    no_text = svc._add_source(session, event, {"document_id": 2, "quote": "cokolwiek"})
    assert missing.chapter_position is None and no_text.char_offset is None
    session.commit()
    sources = {s["quote"]: s for s in svc.event_to_dict(event)["sources"]}
    assert sources["Druga część tekstu."]["chapter_position"] == 2
    index, _ = world.world_events_index(session)
    assert [d["chapter_position"] for d in index[0]["documents"] if d["id"] == 1] == [1]
    # no heading in text_md ("x"): the reader chapter is unknown and the UI falls back to the anchor
    assert [d["reader_chapter"] for d in index[0]["documents"] if d["id"] == 1] == [None]
    # the reader numbers differently: "(wstęp)" is its chapter 1, so editor chapter 1 is reader chapter 2
    session.get(StubDocument, 1).text_md = "Wstęp.\n\n## Pierwszy\nTrump skrytykował Ukrainę w tym dniu.\n\n## Drugi\nDruga część tekstu.\n"
    session.commit()
    index, _ = world.world_events_index(session)
    assert [d["reader_chapter"] for d in index[0]["documents"] if d["id"] == 1] == [2]
    assert [d["quote"] for d in index[0]["documents"] if d["id"] == 1] == ["trump skrytykował Ukrainę w tym dniu."]


def test_backfill_anchors_is_a_dry_run_unless_applied(session, monkeypatch):
    from library import geo_event_source_anchor as anchor

    monkeypatch.setattr("library.db.models.Document", StubDocument)
    event = make(session, "Krytyka Ukrainy")
    row = svc._add_source(session, event, {"document_id": 1, "quote": "Druga część tekstu."})
    other = svc._add_source(session, event, {"document_id": 1, "quote": "nie ma tego"})
    row.chapter_position = row.char_offset = None  # as a source created before the anchor existed
    session.commit()

    preview = anchor.backfill_anchors(session)
    assert preview["checked"] == 2 and preview["located"] == 1 and preview["applied"] is False
    assert preview["unmatched"] == [{"id": other.id, "event_id": event.id, "document_id": 1}]
    session.refresh(row)
    assert row.chapter_position is None
    anchor.backfill_anchors(session, apply=True)
    session.refresh(row)
    assert row.chapter_position == 2
    assert anchor.backfill_anchors(session)["checked"] == 1  # only the unmatched one is still open


def StubDocument_text(doc_id):  # noqa: N802 - the stored text of a fixture document
    return ("Wstęp bez tytułu.\n\n## Pierwszy\nTrump skrytykował\nUkrainę w tym dniu.\n\n"
            "## Drugi\nDruga część tekstu.\n")


def test_the_mention_queue_and_decisions_over_http(client, session):
    add_event_mention(session, 1, 1, "Wybory w Izraelu", None, 2)
    add_event_mention(session, 2, 2, "Wybory w Izraelu", None, 1)
    session.commit()
    queue = client.get("/world_events/unlinked").get_json()
    assert queue["total"] == 1 and queue["mentions"][0]["document_count"] == 2

    made = client.post("/world_events/from_mention", json={"name": "Wybory w Izraelu", "kind": "election"})
    assert made.status_code == 201 and made.get_json()["linked_documents"] == 2
    event_id = made.get_json()["event"]["id"]
    assert client.get("/world_events/unlinked").get_json()["total"] == 0
    index = client.get("/world_events?kind=election").get_json()
    assert index["total"] == 1 and index["events"][0]["document_count"] == 2 and index["events"][0]["id"] == event_id

    assert (
        client.post(
            "/world_events/mentions/unlink", json={"name": "Wybory w Izraelu", "event_id": event_id, "document_id": 1}
        ).get_json()["removed"]
        == 1
    )
    assert client.get("/world_events/unlinked").get_json()["total"] == 1
    relinked = client.post("/world_events/mentions/link", json={"name": "Wybory w Izraelu", "event_id": event_id})
    assert relinked.get_json()["linked_documents"] == 2
    assert (
        client.post(
            "/world_events/mentions/reject", json={"name": "Wybory w Izraelu", "event_id": event_id}
        ).status_code
        == 200
    )
    candidates = client.get("/world_events/candidates?name=wybory w izraelu").get_json()["candidates"]
    assert candidates[0]["event"]["id"] == event_id


def test_decision_endpoints_validate_their_input(client):
    assert client.post("/world_events/mentions/link", json={"name": "", "event_id": 1}).status_code == 400
    assert client.post("/world_events/mentions/link", json={"name": "x", "event_id": "1"}).status_code == 400
    assert client.post("/world_events/mentions/link", json={"name": "x", "event_id": 999}).status_code == 404
    assert (
        client.post("/world_events/mentions/link", json={"name": "x", "event_id": 1, "document_ids": "all"}).status_code
        == 400
    )
    assert client.post("/world_events/from_mention", json={}).status_code == 400
    assert client.post("/world_events/from_mention", json={"name": "Nie ma takiego"}).status_code == 404
    assert client.get("/world_events/candidates").status_code == 400
    assert client.get("/world_events?status=weird").status_code == 400


def test_a_timeline_entry_is_promoted_over_http(client, session):
    add_document_event(session, 10, 1, "Bank podniósł stopy.", "2026-03-01", precision="month")
    session.commit()
    promoted = client.post("/document_events/10/to_world_event", json={"kind": "market"})
    assert promoted.status_code == 201
    body = promoted.get_json()["event"]
    assert body["date_precision"] == "month" and body["sources"][0]["document_id"] == 1
    assert client.post("/document_events/999/to_world_event", json={}).status_code == 404


def test_a_timeline_entry_is_promoted_with_participants_over_http(client, session):
    add_document_event(session, 10, 1, "Bank podniósł stopy.", "2026-03-01", precision="month")
    session.commit()
    promoted = client.post(
        "/document_events/10/to_world_event",
        json={"kind": "market", "participants": [{"type": "country", "ref": "brazylia", "role": "location"}]},
    )
    assert promoted.status_code == 201
    assert [p["role"] for p in promoted.get_json()["event"]["participants"]] == ["location"]
    bad = client.post("/document_events/10/to_world_event", json={"participants": "brazylia"})
    assert bad.status_code == 400
    unknown = client.post(
        "/document_events/10/to_world_event",
        json={"participants": [{"type": "country", "ref": "atlantyda", "role": "location"}]},
    )
    assert unknown.status_code == 404


def test_context_evidence_over_http(client, session):
    both = client.post(
        "/geo_events",
        json={
            "title": "Sankcje",
            "event_date": "2026-03-10",
            "participants": [
                {"type": "country", "ref": "brazylia", "role": "target"},
                {"type": "country", "ref": "stany-zjednoczone", "role": "actor"},
            ],
        },
    ).get_json()["event"]
    context = client.post(
        "/geo_events",
        json={
            "title": "Wybory w Brazylii",
            "event_date": "2026-03-01",
            "participants": [{"type": "country", "ref": "brazylia", "role": "location"}],
        },
    ).get_json()["event"]
    base = {"from": "brazylia", "to": "stany-zjednoczone", "axis": "political", "score": -1, "valid_from": "2026-03-10"}
    refused = client.post("/country_relations", json={**base, "event_ids": [context["id"]]})
    assert refused.status_code == 400 and "context" in refused.get_json()["message"]
    ok = client.post(
        "/country_relations",
        json={**base, "event_ids": [both["id"]], "context_event_ids": [context["id"]], "rationale": "Nowy rząd."},
    )
    assert ok.status_code == 201
    assert sorted(e["kind"] for e in ok.get_json()["assessment"]["evidence"]) == ["context", "direct"]
    assert session.query(CountryRelationEvidence).count() == 2 and session.query(CountryRelationAssessment).count() == 1


def test_sources_cited_without_a_timeline_entry_are_reported_per_chapter(client, session):
    from types import SimpleNamespace

    from library import chunk_review_routes

    text = (
        "Wstęp bez nagłówka.\n\n## Izrael\n\nW Knesecie   wybrano przewodniczącego.\n\n"
        "## Iran\n\nStany Zjednoczone zaatakowały wyspę Keszm.\n"
    )
    doc = SimpleNamespace(id=1, text=text)
    israel = make(session, "Wybory w Izraelu")
    iran = make(session, "Atak na Keszm")
    for event, quote in ((israel, "w knesecie wybrano przewodniczącego"), (iran, "zaatakowały wyspę Keszm")):
        added = client.post(f"/geo_events/{event.id}/sources", json={"document_id": 1, "quote": quote})
        assert added.status_code in (200, 201), added.get_json()

    everything = chunk_review_routes._registry_sources(session, doc, None)
    assert sorted(item["event"]["title"] for item in everything) == ["Atak na Keszm", "Wybory w Izraelu"]
    first = chunk_review_routes._registry_sources(session, doc, 1)
    second = chunk_review_routes._registry_sources(session, doc, 2)
    assert [item["event"]["title"] for item in first] == ["Wybory w Izraelu"]
    assert [item["event"]["title"] for item in second] == ["Atak na Keszm"]
    assert {"id", "title", "status", "event_date"} <= set(first[0]["event"])
    assert chunk_review_routes._registry_sources(session, doc, 9) == []
    assert chunk_review_routes._registry_sources(session, SimpleNamespace(id=2, text=text), None) == []


def test_promoted_entries_are_reported_back_to_the_timeline_panel(client, session):
    from library import chunk_review_routes

    add_document_event(session, 20, 1, "Wstrzymano dostawy gazu.", "2022-08-01", precision="month")
    add_document_event(session, 21, 1, "Inny wpis.", "2023-01-01", precision="year")
    session.commit()
    created = client.post("/document_events/20/to_world_event", json={"title": "Nord Stream 1 wstrzymany"})
    assert created.status_code == 201

    promoted = chunk_review_routes._promoted_world_events(session, [20, 21])

    assert promoted == {20: [{"id": created.get_json()["event"]["id"], "title": "Nord Stream 1 wstrzymany"}]}
    assert chunk_review_routes._promoted_world_events(session, []) == {}


@pytest.mark.parametrize(
    "scenario", ["match", "longer_source_quote", "two_events", "two_rows", "different_date", "different_range", "repeated_quote"],
)
def test_timeline_matches_a_confirmed_registry_source(session, monkeypatch, scenario):
    from datetime import date

    from library import chunk_review_routes
    from library.db.models import DocumentEvent

    quote = "2027 to w Polsce rok wyborczy."
    doc = session.get(StubDocument, 1)
    doc.text = quote if scenario != "repeated_quote" else f"{quote}\n\n## Inny rozdzia\u0142\n\n{quote}"
    source_quote = quote
    if scenario == "longer_source_quote":
        source_quote = f"Jak wiadomo, {quote}"
        doc.text = source_quote
    doc.published_on = None
    doc.enrichment_run_at = None
    session.flush()
    event = make(session, "Rok wyborczy w Polsce", event_date="2027", kind="election", status="confirmed",
                 source={"document_id": doc.id, "quote": source_quote})
    if scenario == "two_events":
        make(session, "Rozmowa o wyborach", event_date="2027", status="confirmed",
             source={"document_id": doc.id, "quote": quote})

    row = DocumentEvent(
        id=2629, document_id=doc.id, chapter_position=0, date_text="2027",
        event_date=date(2028 if scenario == "different_date" else 2027, 1, 1),
        event_date_end=date(2028 if scenario in {"different_date", "different_range"} else 2027, 12, 31),
        date_precision="year", sort_year=2027,
        description="Rok wyborczy w Polsce.", anchor_quote="2027 to w Polsce\nrok wyborczy.",
    )
    session.add(row)
    if scenario == "two_rows":
        session.add(DocumentEvent(
            id=2630, document_id=doc.id, chapter_position=0, date_text="2027", event_date=date(2027, 1, 1),
            date_precision="year", sort_year=2027, description="Inne wydarzenie", anchor_quote=quote,
        ))
    session.commit()

    monkeypatch.setattr(chunk_review_routes, "Document", StubDocument)
    monkeypatch.setattr(chunk_review_routes, "get_scoped_session", lambda: session)
    app = Flask(__name__)
    app.register_blueprint(chunk_review_routes.bp)
    response = app.test_client().get("/document/1/events?chapter_position=0")
    assert response.status_code == 200
    data = response.get_json()
    assert data["events"][0]["id"] == 2629
    if scenario in {"match", "longer_source_quote"}:
        assert data["events"][0]["world_events"] == [{"id": event.id, "title": event.title}]
        assert data["registry_sources"] == []
    else:
        assert all(not row["world_events"] for row in data["events"])
        assert len(data["registry_sources"]) == (2 if scenario == "two_events" else 1)
    assert event.sources[0].document_event_id is None


def test_a_quote_contained_in_a_cited_one_is_not_a_second_source(session):
    event = make(session, "Krytyka Ukrainy")
    longer = "trump skrytykował Ukrainę w tym dniu."
    first = svc._add_source(session, event, {"document_id": 1, "quote": "skrytykował Ukrainę w tym dniu"})
    wider = svc._add_source(session, event, {"document_id": 1, "quote": longer})
    inner = svc._add_source(session, event, {"document_id": 1, "quote": "skrytykował Ukrainę w tym"})
    assert first.id == wider.id == inner.id and wider.anchor_quote == longer and len(event.sources) == 1
    # another stance, another document and a mere word stay separate sources
    svc._add_source(session, event, {"document_id": 1, "quote": longer[:-1], "stance": "disputes"})
    svc._add_source(session, event, {"document_id": 2, "quote": longer})
    svc._add_source(session, event, {"document_id": 1, "quote": "Ukrainę"})
    assert len(event.sources) == 4
