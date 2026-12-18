"""HTTP contract of /ner_gazetteer with mocked sessions and in-memory SQLite."""

import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

import flask
from sqlalchemy import JSON, MetaData, create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from library import ner_gazetteer_routes as routes
from library.db.models import GeocodeCache, NerGazetteerEntry


@pytest.fixture
def client():
    app = flask.Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(routes.bp)

    @app.before_request
    def auth():
        flask.g.auth = SimpleNamespace(kind=flask.request.headers.get("X-Kind", "service"), key_name="test-key")

    return app.test_client()


@pytest.fixture
def api(client, monkeypatch):
    session = MagicMock()
    session.get.return_value = None
    session.scalars.return_value.first.return_value = None
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    invalidate = MagicMock()
    monkeypatch.setattr(routes, "invalidate_cache", invalidate)
    return client, session, invalidate


@pytest.fixture
def db_api(client, monkeypatch):
    metadata = MetaData()
    cache_table = GeocodeCache.__table__.to_metadata(metadata)
    entry_table = NerGazetteerEntry.__table__.to_metadata(metadata)
    cache_table.c.raw.type = JSON()
    entry_table.c.patterns.type = JSON()
    entry_table.c.patterns.server_default = None
    engine = create_engine("sqlite://")
    engine.dialect.colspecs = {**engine.dialect.colspecs, JSONB: JSON}
    try:
        metadata.create_all(engine)
        with Session(engine) as session:
            monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
            monkeypatch.setattr(routes, "invalidate_cache", MagicMock())
            yield client, session
    finally:
        engine.dispose()


def city(**overrides):
    return {"kind": "city", "name_pl": "Teksas", "patterns": ["teksas*"], **overrides}


def alias(name_pl="Ras Isa"):
    return {"kind": "geocode_alias", "name_pl": name_pl, "geocode_alias": "Ras Isa, Yemen"}


def stored(**overrides):
    values = dict(id=7, kind="city", name_pl="Teksas", patterns=["teksas*"], geocode_alias=None, note=None,
                  source_document_id=None, created_by="test-key", created_at=datetime.datetime(2026, 10, 17))
    values.update(overrides)
    return NerGazetteerEntry(**values)


@pytest.mark.parametrize("kind", ["user", "read_only", ""])
@pytest.mark.parametrize("method,path", [("post", "/ner_gazetteer"), ("patch", "/ner_gazetteer/7"),
                                         ("delete", "/ner_gazetteer/7")])
def test_writes_service_only(api, kind, method, path):
    client, session, invalidate = api
    assert getattr(client, method)(path, json=city(), headers={"X-Kind": kind}).status_code == 403
    session.add.assert_not_called()
    session.commit.assert_not_called()
    invalidate.assert_not_called()


def test_list_filters_by_kind_and_validates(api):
    client, session, _ = api
    session.scalars.return_value.all.return_value = [stored()]
    response = client.get("/ner_gazetteer?kind=city")
    assert response.status_code == 200
    assert response.get_json()["entries"][0]["name_pl"] == "Teksas"
    assert client.get("/ner_gazetteer?kind=nope").status_code == 400


def test_post_creates_and_invalidates(api):
    client, session, invalidate = api
    response = client.post("/ner_gazetteer", json=city(note="doc 10872", source_document_id=10872))
    assert response.status_code == 201
    added = session.add.call_args.args[0]
    assert added.name_pl == "Teksas"
    assert added.patterns == ["teksas*"]
    assert added.created_by == "test-key"
    assert added.source_document_id == 10872
    session.commit.assert_called_once()
    invalidate.assert_called_once()


@pytest.mark.parametrize("payload", [
    city(patterns=["a*"]), city(kind="nope"), city(name_pl=""), {"kind": "geocode_alias", "name_pl": "X"},
])
def test_post_validation_errors(api, payload):
    client, session, invalidate = api
    assert client.post("/ner_gazetteer", json=payload).status_code == 400
    session.add.assert_not_called()
    invalidate.assert_not_called()


def test_post_bad_body_and_source_id(api):
    client, _, _ = api
    assert client.post("/ner_gazetteer", data="x", content_type="application/json").status_code == 400
    assert client.post("/ner_gazetteer", json=city(source_document_id=-1)).status_code == 400
    assert client.post("/ner_gazetteer", json=city(note=5)).status_code == 400


def test_post_duplicate_conflict(api):
    client, session, invalidate = api
    session.scalars.return_value.first.return_value = 3
    assert client.post("/ner_gazetteer", json=city()).status_code == 409
    session.add.assert_not_called()
    invalidate.assert_not_called()


def test_post_race_integrity_error_is_conflict(api):
    client, session, invalidate = api
    session.commit.side_effect = IntegrityError("stmt", {}, Exception("dup"))
    assert client.post("/ner_gazetteer", json=city()).status_code == 409
    session.rollback.assert_called_once()
    invalidate.assert_not_called()


def test_patch_updates_validates_and_invalidates(api):
    client, session, invalidate = api
    entry = stored()
    session.get.return_value = entry
    response = client.patch("/ner_gazetteer/7", json={"patterns": ["teksas*", "texas*"], "note": "x"})
    assert response.status_code == 200
    assert entry.patterns == ["teksas*", "texas*"]
    assert entry.note == "x"
    invalidate.assert_called_once()


def test_patch_not_found_invalid_and_duplicate(api):
    client, session, invalidate = api
    assert client.patch("/ner_gazetteer/7", json={"note": "x"}).status_code == 404
    session.get.return_value = stored()
    assert client.patch("/ner_gazetteer/7", json={"patterns": ["a*"]}).status_code == 400
    session.scalars.return_value.first.return_value = 9
    assert client.patch("/ner_gazetteer/7", json={"name_pl": "Inny"}).status_code == 409
    invalidate.assert_not_called()


def test_delete(api):
    client, session, invalidate = api
    assert client.delete("/ner_gazetteer/7").status_code == 404
    session.get.return_value = stored()
    response = client.delete("/ner_gazetteer/7")
    assert response.status_code == 200
    assert response.get_json()["deleted_entry_id"] == 7
    session.delete.assert_called_once()
    invalidate.assert_called_once()


@pytest.mark.parametrize("queries", [("Ras Isa",), ("Ras ISA",), ("Ras ISA", "ras isa")])
def test_post_alias_clears_matching_negative_rows(db_api, queries):
    client, session = db_api
    session.add_all(GeocodeCache(query=query, resolved=False) for query in queries)
    session.commit()

    response = client.post("/ner_gazetteer", json=alias())

    assert response.status_code == 201
    assert response.get_json()["geocode_cache_cleared"] == len(queries)
    assert session.scalars(select(GeocodeCache.query)).all() == []


def test_post_alias_preserves_other_names_and_resolved_rows(db_api):
    client, session = db_api
    session.add_all([
        GeocodeCache(query="Lahij", resolved=False),
        GeocodeCache(query="Ras Isa", resolved=True),
    ])
    session.commit()

    response = client.post("/ner_gazetteer", json=alias())

    assert response.status_code == 201
    assert response.get_json()["geocode_cache_cleared"] == 0
    assert set(session.execute(select(GeocodeCache.query, GeocodeCache.resolved)).all()) == {
        ("Lahij", False), ("Ras Isa", True),
    }


def test_post_city_preserves_negative_row(db_api):
    client, session = db_api
    session.add(GeocodeCache(query="Teksas", resolved=False))
    session.commit()

    response = client.post("/ner_gazetteer", json=city())

    assert response.status_code == 201
    assert response.get_json()["geocode_cache_cleared"] == 0
    assert session.scalars(select(GeocodeCache.query)).all() == ["Teksas"]


@pytest.mark.parametrize("changes,name_pl,cleared", [
    ({"geocode_alias": "Ras Issa, Yemen"}, "Ras Isa", 1),
    ({"name_pl": "Ras Issa"}, "Ras Issa", 1),
    ({"note": "Updated note"}, "Ras Isa", 0),
    ({"geocode_alias": " Ras Isa, Yemen "}, "Ras Isa", 0),
])
def test_patch_alias_clears_negative_row_when_alias_fields_change(db_api, changes, name_pl, cleared):
    client, session = db_api
    created = client.post("/ner_gazetteer", json=alias())
    assert created.status_code == 201
    entry_id = created.get_json()["entry"]["id"]
    session.add(GeocodeCache(query=name_pl, resolved=False))
    session.commit()

    response = client.patch(f"/ner_gazetteer/{entry_id}", json=changes)

    assert response.status_code == 200
    assert response.get_json()["geocode_cache_cleared"] == cleared
    assert session.scalars(select(GeocodeCache.query)).all() == ([] if cleared else [name_pl])


def test_post_alias_rolls_back_entry_and_cache_deletion_together(db_api):
    client, session = db_api
    session.add(GeocodeCache(query="Ras Isa", resolved=False))
    session.commit()

    @event.listens_for(session, "before_commit", once=True)
    def reject_commit(session):
        assert session.scalars(select(NerGazetteerEntry.name_pl)).all() == ["Ras Isa"]
        assert session.scalars(select(GeocodeCache.query)).all() == []
        raise RuntimeError("Commit failed")

    with pytest.raises(RuntimeError, match="Commit failed"):
        client.post("/ner_gazetteer", json=alias())

    assert session.scalars(select(NerGazetteerEntry.name_pl)).all() == []
    assert session.scalars(select(GeocodeCache.query)).all() == ["Ras Isa"]
