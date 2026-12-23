"""Dictionary of organization types: seed vs migration, validation and the REST routes (isolated SQLite)."""

import importlib.util
import json
import pathlib

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

from flask import Flask  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from library import organization_type_routes as routes  # noqa: E402
from library import organization_type_store as store  # noqa: E402
from library.db.models import OrganizationType  # noqa: E402

MIGRATION = (
    pathlib.Path(__file__).resolve().parents[2] / "alembic" / "versions" / "b2d6f8a41c97_organization_types_dictionary.py"
)


def load_migration():
    spec = importlib.util.spec_from_file_location("organization_types_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- the seed in code equals what the migration inserted ---------------------------------------------------------


def test_code_seed_matches_the_migration_seed():
    migration = load_migration()
    assert [(t.code, t.label, t.sort_order, t.description) for t in store.SEED_TYPES] == list(migration._SEED)


def test_every_legacy_spelling_maps_onto_a_seeded_code():
    migration = load_migration()
    codes = {t.code for t in store.SEED_TYPES}
    assert set(migration._LEGACY.values()) <= codes
    # the values found on the NAS on 2026-12-02 (and the literals the importers wrote) are all covered
    for spelling in (
        "country", "media", "jednostka wojskowa (hist.)", "agency", "firma górnicza", "military",
        "milicja / formacja zbrojna", "armia (historyczna)", "prywatna firma wojskowa", "formacja paramilitarna",
        "ngo", "research institute", "siły zbrojne", "państwo / instytucja", "blok polityczny",
        "firma naftowo-gazowa", "partia / ruch polityczny", "firma", "company",
    ):
        assert spelling in migration._LEGACY


def test_the_slug_of_an_unmapped_value_is_a_valid_code():
    migration = load_migration()
    for value in ("Zażółć gęślą jaźń", "123 numer", "  --  ", "x" * 80):
        slug = migration._slug(value)
        assert store.CODE_PATTERN.fullmatch(slug) or len(slug) == 1, (value, slug)
        assert len(slug) <= 30


# --- validation of an organization write -----------------------------------------------------------------------


@pytest.fixture
def seed_only(monkeypatch):
    """No database: reads without a session must come from the code seed, never from a real server."""
    monkeypatch.setattr(store, "_fetch_rows", lambda session=None: store.SEED_TYPES)
    store.bust_cache()
    yield
    store.bust_cache()


def test_blank_type_means_no_type(seed_only):
    assert store.check_organization_type(None) == (None, None)
    assert store.check_organization_type("   ") == (None, None)


def test_a_known_code_is_accepted_and_a_free_text_spelling_is_refused(seed_only):
    assert store.check_organization_type(" special_unit ") == ("special_unit", None)
    value, problem = store.check_organization_type("siły zbrojne")
    assert value is None and "Nieznany typ" in problem and "special_unit" not in problem
    assert store.check_organization_type(5)[1] is not None


def test_new_type_validation():
    values, problem = store.check_new_type(code="think_tank", label="  Think   tank ", sort_order=91, description="Opis")
    assert problem is None and values == {
        "code": "think_tank", "label": "Think tank", "sort_order": 91, "description": "Opis",
    }
    for bad in (
        {"code": "Bad Code", "label": "x"}, {"code": "a", "label": "x"}, {"code": "ok_code", "label": ""},
        {"code": "ok_code", "label": "x" * 81}, {"code": "ok_code", "label": "x", "sort_order": -1},
        {"code": "ok_code", "label": "x", "sort_order": True}, {"code": "ok_code", "label": "x", "description": "d" * 301},
    ):
        assert store.check_new_type(**bad)[0] is None, bad


# --- REST routes ------------------------------------------------------------------------------------------------


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE organizations (id INTEGER PRIMARY KEY, organization_type TEXT, review_prompt_versions JSON)"))
    OrganizationType.__table__.create(engine)
    with Session(engine) as session:
        session.add_all([
            OrganizationType(code="country", label="Państwo", sort_order=10),
            OrganizationType(code="company", label="Firma", sort_order=60),
            OrganizationType(code="special_unit", label="Jednostka specjalna", sort_order=36),
            OrganizationType(code="military", label="military", sort_order=500),
        ])
        session.execute(text(
            "INSERT INTO organizations (id, organization_type) VALUES "
            "(1, 'country'), (2, 'company'), (3, 'company'), (4, 'military'), (5, NULL), (6, NULL), (7, NULL)"
        ))
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def http(session, monkeypatch):
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    store.bust_cache()
    app = Flask(__name__)
    app.register_blueprint(routes.organization_types_bp)
    yield app.test_client()
    store.bust_cache()


def types_by_code(response):
    return {t["code"]: t for t in response.get_json()["types"]}


def test_list_has_counts_order_and_the_untyped_total(http):
    body = http.get("/organization_types").get_json()
    assert [t["code"] for t in body["types"]] == ["country", "special_unit", "company", "military"]
    counts = {t["code"]: t["organization_count"] for t in body["types"]}
    assert counts == {"country": 1, "special_unit": 0, "company": 2, "military": 1}
    assert body["untyped_count"] == 3


def test_add_a_type(http):
    created = http.post("/organization_types", json={"code": "think_tank", "label": "Think tank", "sort_order": 91})
    assert created.status_code == 201
    assert created.get_json()["type"]["organization_count"] == 0
    assert http.post("/organization_types", json={"code": "think_tank", "label": "Inny"}).status_code == 409
    assert http.post("/organization_types", json={"code": "Bad Code", "label": "x"}).status_code == 400
    assert http.post("/organization_types", data="nie json").status_code == 400
    assert "think_tank" in types_by_code(http.get("/organization_types"))


def test_edit_label_order_and_description_but_never_the_code(http):
    response = http.patch(
        "/organization_types/special_unit",
        json={"label": "Jednostka specjalna (SSO, GUR)", "sort_order": 37, "description": "  Opis  jednostki "},
    )
    assert response.status_code == 200
    item = types_by_code(http.get("/organization_types"))["special_unit"]
    assert item["label"] == "Jednostka specjalna (SSO, GUR)" and item["sort_order"] == 37
    assert item["description"] == "Opis jednostki"
    assert http.patch("/organization_types/special_unit", json={"description": None}).status_code == 200
    assert types_by_code(http.get("/organization_types"))["special_unit"]["description"] is None
    assert http.patch("/organization_types/special_unit", json={"code": "x"}).status_code == 400
    assert http.patch("/organization_types/special_unit", json={"label": ""}).status_code == 400
    assert http.patch("/organization_types/nope", json={"label": "x"}).status_code == 404


def test_only_an_unused_type_can_be_deleted(http):
    used = http.delete("/organization_types/company")
    assert used.status_code == 409 and used.get_json()["organization_count"] == 2
    assert http.delete("/organization_types/country").status_code == 409
    assert http.delete("/organization_types/special_unit").status_code == 200
    assert http.delete("/organization_types/special_unit").status_code == 404
    assert "special_unit" not in types_by_code(http.get("/organization_types"))


def test_merge_moves_organizations_and_removes_the_source(http, session):
    session.execute(text("UPDATE organizations SET review_prompt_versions = :versions WHERE id = 4"), {
        "versions": json.dumps({"organization_type": "organization_type_backfill-v2", "description": "older"}),
    })
    session.commit()
    response = http.post("/organization_types/military/merge", json={"target": "special_unit"})
    assert response.status_code == 200 and response.get_json()["moved"] == 1
    assert session.execute(text("SELECT organization_type FROM organizations WHERE id = 4")).scalar() == "special_unit"
    versions = session.execute(text("SELECT review_prompt_versions FROM organizations WHERE id = 4")).scalar()
    assert json.loads(versions) == {"description": "older"}
    codes = types_by_code(http.get("/organization_types"))
    assert "military" not in codes and codes["special_unit"]["organization_count"] == 1


@pytest.mark.parametrize("path,body,status", [
    ("/organization_types/military/merge", {}, 400),
    ("/organization_types/military/merge", {"target": "military"}, 400),
    ("/organization_types/country/merge", {"target": "company"}, 400),
    ("/organization_types/military/merge", {"target": "country"}, 400),
    ("/organization_types/nope/merge", {"target": "company"}, 404),
    ("/organization_types/military/merge", {"target": "nope"}, 404),
])
def test_merge_refuses_bad_requests_and_changes_nothing(http, session, path, body, status):
    assert http.post(path, json=body).status_code == status
    assert session.execute(text("SELECT count(*) FROM organization_types")).scalar() == 4
