"""Organization headquarters geocoding and related persons/places, without network or DB."""

from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from library import organization_registry, organization_source_sync
from library.db.engine import Base
from library.db.models import GeocodeCache, GeoEvent, GeoEventOrganization, Organization, OrganizationCountry
from library.organization_location import (
    absorb_organization,
    add_country,
    country_organization_ids,
    country_suggestions,
    geocode_headquarters,
    organization_note,
    organization_note_for,
    related_persons,
    related_places,
    remove_country,
)
from tests.unit.geo_sqlite_support import add_organization, create_schema, make_engine


def _org(address):
    return Organization(canonical_name="Acme", headquarters_address=address,
                        latitude=1.0, longitude=2.0)


@pytest.fixture
def event_merge_session():
    engine = make_engine()
    create_schema(engine)
    # As in geo_sqlite_support, PostgreSQL-only supporting tables use untyped
    # columns. The event tables retain their real UNIQUE and RESTRICT constraints.
    with engine.begin() as connection:
        for name in (
            "users", "organization_aliases", "organization_ambiguous_aliases",
            "organization_identifiers", "organization_relations", "organization_countries",
            "entity_relations", "document_organizations", "information_sources",
        ):
            columns = ["id INTEGER PRIMARY KEY"] + [
                c.name for c in Base.metadata.tables[name].columns if c.name != "id"
            ]
            connection.execute(text(f"CREATE TABLE {name} ({', '.join(columns)})"))
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        connection.commit()
        with Session(connection) as session:
            add_organization(session, 1074, "Partii Demokratycznej")
            add_organization(session, 1816, "Partia Demokratyczna")
            session.add(GeoEvent(id=68, title="Party event", date_precision="unknown"))
            session.flush()
            session.add(GeoEventOrganization(id=2, event_id=68, organization_id=1074, role="organizer"))
            session.flush()
            yield session
    engine.dispose()


def test_merge_partii_demokratycznej_event_68_into_partia_demokratyczna(event_merge_session):
    """doc #11326, org 1074 "Partii Demokratycznej" organizer of event 68,
    merged into org 1816 "Partia Demokratyczna".
    """
    session = event_merge_session
    result = organization_registry.merge(session, 1074, 1816)
    session.flush()
    session.expire_all()

    assert result["source_organization_deleted"] is True
    assert session.get(Organization, 1074) is None
    row = session.get(GeoEventOrganization, 2)
    assert (row.event_id, row.organization_id, row.role) == (68, 1816, "organizer")


@pytest.mark.parametrize("target_role", ["organizer", "actor"])
def test_merge_event_roles_drops_only_same_event_and_role(event_merge_session, target_role):
    session = event_merge_session
    session.add(GeoEventOrganization(id=3, event_id=68, organization_id=1816, role=target_role))
    session.flush()

    organization_registry.merge(session, 1074, 1816)
    session.flush()
    session.expire_all()

    rows = session.scalars(select(GeoEventOrganization).order_by(GeoEventOrganization.id)).all()
    expected = [(3, 1816, "organizer")] if target_role == "organizer" else [
        (2, 1816, "organizer"), (3, 1816, "actor"),
    ]
    assert [(row.id, row.organization_id, row.role) for row in rows] == expected
    assert session.get(Organization, 1074) is None


@pytest.mark.parametrize("target_role,moved,in_both", [
    (None, 1, 0), ("organizer", 0, 1), ("actor", 1, 0),
])
def test_merge_preview_counts_event_roles(event_merge_session, target_role, moved, in_both):
    session = event_merge_session
    if target_role:
        session.add(GeoEventOrganization(id=3, event_id=68, organization_id=1816, role=target_role))
        session.flush()
    effects = organization_source_sync.merge_preview(session, 1074, 1816)["effects"]

    assert effects["event_roles_moved"] == moved
    assert effects["event_roles_in_both"] == in_both
    assert session.get(GeoEventOrganization, 2).organization_id == 1074
    assert session.get(Organization, 1074) is not None


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("resolved", [False, True])
def test_geocode_headquarters_cache_and_coordinates(monkeypatch, cached, resolved):
    session = MagicMock()
    organization = _org("Aleje Jerozolimskie 1, Warszawa")
    hit = {"display_name": "Warszawa, Polska", "lat": "52.2297", "lon": "21.0122",
           "class": "building", "type": "yes", "importance": 0.4} if resolved else None
    row = GeocodeCache(id=7, query=organization.headquarters_address, resolved=resolved,
                       lat=hit["lat"] if hit else None, lon=hit["lon"] if hit else None)
    session.query.return_value.filter.return_value.one_or_none.return_value = row if cached else None
    geocode = MagicMock(return_value=hit)
    monkeypatch.setattr("library.organization_location.locationiq_client.geocode", geocode)

    assert geocode_headquarters(session, organization) is resolved
    if cached:
        geocode.assert_not_called()
        session.add.assert_not_called()
    else:
        geocode.assert_called_once_with("Aleje Jerozolimskie 1, Warszawa")
        created = session.add.call_args.args[0]
        assert created.resolved is resolved and created.raw == hit
    if resolved:
        assert organization.latitude == hit["lat"] and organization.longitude == hit["lon"]
    else:
        # a miss must not leave a stale point from a previous address
        assert organization.latitude is None and organization.longitude is None
    session.commit.assert_not_called()


@pytest.mark.parametrize("address", [None, "", "   "])
def test_geocode_headquarters_blank_address_clears_point_without_lookup(monkeypatch, address):
    session = MagicMock()
    geocode = MagicMock()
    monkeypatch.setattr("library.organization_location.locationiq_client.geocode", geocode)
    organization = _org(address)

    assert geocode_headquarters(session, organization) is False
    assert organization.latitude is None and organization.longitude is None
    geocode.assert_not_called()
    session.query.assert_not_called()


def test_related_persons_shapes_rows():
    session = MagicMock()
    session.execute.return_value.all.return_value = [
        MagicMock(id=3, canonical_name="Jan Kowalski", shared_documents=4),
        MagicMock(id=9, canonical_name="Anna Nowak", shared_documents=1),
    ]
    assert related_persons(session, 836) == [
        {"id": 3, "canonical_name": "Jan Kowalski", "shared_documents": 4},
        {"id": 9, "canonical_name": "Anna Nowak", "shared_documents": 1},
    ]


def test_related_places_shapes_rows_and_casts_coordinates():
    session = MagicMock()
    session.execute.return_value.all.return_value = [
        MagicMock(name_="x", display_name="Kijów, Ukraina", lat="50.45", lon="30.52",
                  shared_documents=2, mentions=None),
    ]
    row = session.execute.return_value.all.return_value[0]
    row.name = "Kijów"

    (place,) = related_places(session, 836)
    assert place == {"name": "Kijów", "display_name": "Kijów, Ukraina", "lat": 50.45, "lon": 30.52,
                     "shared_documents": 2, "mentions": 0}


def test_related_places_query_keeps_only_resolved_geocodes():
    session = MagicMock()
    session.execute.return_value.all.return_value = []
    related_places(session, 836)
    sql = str(session.execute.call_args.args[0])
    assert "geocode_cache.resolved" in sql and "document_entities.entity_type IN" in sql


# --- countries ---------------------------------------------------------------


def _session_with_existing(row):
    session = MagicMock()
    session.execute.return_value.scalars.return_value.first.return_value = row
    return session


def test_add_country_creates_row_for_known_slug():
    session = _session_with_existing(None)
    country, created = add_country(session, 836, " Jemen ", "operates_in", " od 2015 ")
    assert created is True
    assert country["country_slug"] == "jemen" and country["name_pl"] == "Jemen"
    assert country["relation"] == "operates_in" and country["note"] == "od 2015"
    session.add.assert_called_once()
    session.commit.assert_not_called()


def test_add_country_existing_pair_is_idempotent_and_only_updates_note():
    existing = OrganizationCountry(id=5, organization_id=836, country_slug="jemen", relation="operates_in", note="old")
    session = _session_with_existing(existing)
    country, created = add_country(session, 836, "jemen", "operates_in", "new")
    assert created is False and country["id"] == 5 and existing.note == "new"
    session.add.assert_not_called()


def test_add_country_keeps_note_when_none_given():
    existing = OrganizationCountry(id=5, organization_id=836, country_slug="jemen", relation="operates_in", note="keep")
    add_country(_session_with_existing(existing), 836, "jemen", "operates_in")
    assert existing.note == "keep"


@pytest.mark.parametrize("slug,relation", [("atlantyda", "operates_in"), ("", "operates_in"),
                                           (None, "operates_in"), ("jemen", "owns")])
def test_add_country_rejects_unknown_slug_or_relation(slug, relation):
    session = _session_with_existing(None)
    with pytest.raises(ValueError):
        add_country(session, 836, slug, relation)
    session.add.assert_not_called()


def test_remove_country_only_for_own_organization():
    session = MagicMock()
    session.get.return_value = OrganizationCountry(id=5, organization_id=999, country_slug="jemen", relation="linked_to")
    assert remove_country(session, 836, 5) is False
    session.delete.assert_not_called()

    row = OrganizationCountry(id=5, organization_id=836, country_slug="jemen", relation="linked_to")
    session.get.return_value = row
    assert remove_country(session, 836, 5) is True
    session.delete.assert_called_once_with(row)

    session.get.return_value = None
    assert remove_country(session, 836, 6) is False


def test_country_suggestions_count_documents_and_skip_attached():
    session = MagicMock()
    docs_tags = ["kraj-jemen,kraj-jemen,polityka", "kraj-jemen,kraj-zjednoczone-emiraty-arabskie", None,
                 "kraj-polska,kraj-nieistniejacy"]
    attached = ["polska"]
    session.execute.return_value.scalars.return_value.all.side_effect = [docs_tags, attached]

    assert country_suggestions(session, 836) == [
        {"country_slug": "jemen", "name_pl": "Jemen", "documents": 2},
        {"country_slug": "zjednoczone-emiraty-arabskie", "name_pl": "Zjednoczone Emiraty Arabskie", "documents": 1},
    ]


def test_absorb_organization_moves_countries_and_fills_empty_fields():
    source = Organization(id=1, canonical_name="Src", headquarters_address="Aden", latitude=12.8, longitude=45.0,
                          website="https://src.example", obsidian_note_path="n/src.md")
    target = Organization(id=2, canonical_name="Dst", website="https://dst.example")
    moved = OrganizationCountry(id=10, organization_id=1, country_slug="jemen", relation="operates_in")
    dup = OrganizationCountry(id=11, organization_id=1, country_slug="polska", relation="based_in")
    on_target = [MagicMock(country_slug="polska", relation="based_in")]
    session = MagicMock()
    session.execute.return_value.scalars.side_effect = [
        iter(on_target), MagicMock(all=lambda: [moved, dup]), iter([]), MagicMock(all=lambda: []),
    ]

    absorb_organization(session, source, target)

    assert moved.organization_id == 2
    session.delete.assert_called_once_with(dup)
    assert target.headquarters_address == "Aden" and float(target.latitude) == 12.8
    assert target.website == "https://dst.example"  # target's own value wins
    assert target.obsidian_note_path == "n/src.md"


def test_absorb_organization_appends_new_links_and_keeps_target_labels():
    wiki = "https://pl.wikipedia.org/wiki/NATO"
    source = Organization(id=1, canonical_name="Src", links=[
        {"url": wiki, "label": "stara etykieta"}, {"url": "https://www.nato.int", "label": "NATO"}])
    target = Organization(id=2, canonical_name="Dst", links=[{"url": wiki, "label": "Wikipedia"}])
    session = MagicMock()
    session.execute.return_value.scalars.side_effect = [iter([]), MagicMock(all=lambda: []), iter([]), MagicMock(all=lambda: [])]

    absorb_organization(session, source, target)

    assert target.links == [{"url": wiki, "label": "Wikipedia"}, {"url": "https://www.nato.int", "label": "NATO"}]


@pytest.mark.parametrize("links,expected", [
    (None, None),
    ([], None),
    ([{"url": "https://www.nato.int", "label": "NATO"}], None),
    ([{"url": "https://pl.wikipedia.org/wiki/NATO", "label": ""}], "https://pl.wikipedia.org/wiki/NATO"),
    ([{"url": "https://www.nato.int"}, {"url": "https://en.wikipedia.org/wiki/NATO"}], "https://en.wikipedia.org/wiki/NATO"),
    # A look-alike host must not count as Wikipedia.
    ([{"url": "https://wikipedia.org.evil.example/wiki/NATO"}], None),
    ([{"url": "ftp://pl.wikipedia.org/wiki/NATO"}], None),
])
def test_wikipedia_url_picks_the_first_wikipedia_link(links, expected):
    from library.organization_location import wikipedia_url

    assert wikipedia_url(links) == expected


def test_absorb_organization_keeps_target_headquarters():
    source = Organization(id=1, canonical_name="Src", headquarters_address="Aden", latitude=12.8, longitude=45.0)
    target = Organization(id=2, canonical_name="Dst", headquarters_address="Warszawa")
    session = MagicMock()
    session.execute.return_value.scalars.side_effect = [iter([]), MagicMock(all=lambda: []), iter([]), MagicMock(all=lambda: [])]
    absorb_organization(session, source, target)
    assert target.headquarters_address == "Warszawa" and target.latitude is None


def test_organization_note_blank_path_skips_query():
    session = MagicMock()
    assert organization_note(session, None) is None
    assert organization_note(session, "  ") is None
    session.execute.assert_not_called()


def test_organization_note_missing_document():
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = None
    assert organization_note(session, "Kraje/Iran.md") is None


def test_organization_note_prefers_text_md_and_tries_both_url_spellings():
    session = MagicMock()
    doc = MagicMock(id=10159, title="Iran", text_md="# Iran", text="raw")
    session.execute.return_value.scalar_one_or_none.return_value = doc
    assert organization_note(session, "/Kraje/Iran.md") == {
        "document_id": 10159, "title": "Iran", "text_md": "# Iran"}
    statement = str(session.execute.call_args[0][0].compile(compile_kwargs={"literal_binds": True}))
    assert "obsidian://Kraje/Iran.md" in statement
    assert "obsidian://02-wiedza/Kraje/Iran.md" in statement


def test_country_organization_ids_empty_input_skips_query():
    session = MagicMock()
    assert country_organization_ids(session, [None, ""]) == {}
    session.execute.assert_not_called()


def test_country_organization_ids_maps_slug_to_country_organization():
    session = MagicMock()
    session.execute.return_value.all.return_value = [("iran", 39)]
    assert country_organization_ids(session, ["iran", "irak"]) == {"iran": 39}
    statement = str(session.execute.call_args[0][0].compile(compile_kwargs={"literal_binds": True}))
    assert "based_in" in statement and "'country'" in statement


def test_organization_note_for_prefers_linked_document():
    session = MagicMock()
    session.get.return_value = MagicMock(id=10159, title="Iran", text_md="# Iran", text="raw")
    organization = Organization(canonical_name="Iran", primary_note_document_id=10159,
                                obsidian_note_path="Kraje/Inna.md")
    assert organization_note_for(session, organization) == {
        "document_id": 10159, "title": "Iran", "text_md": "# Iran"}
    session.execute.assert_not_called()


def test_organization_note_for_falls_back_to_path_when_link_is_unset_or_dangling():
    session = MagicMock()
    session.get.return_value = None
    doc = MagicMock(id=7, title="Iran", text_md="", text="plain")
    session.execute.return_value.scalar_one_or_none.return_value = doc
    organization = Organization(canonical_name="Iran", primary_note_document_id=99,
                                obsidian_note_path="Kraje/Iran.md")
    assert organization_note_for(session, organization)["document_id"] == 7
    assert organization_note_for(MagicMock(), Organization(canonical_name="X")) is None
