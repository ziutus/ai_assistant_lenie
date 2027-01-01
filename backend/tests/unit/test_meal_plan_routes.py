"""The plan's and list's endpoints on an in-memory database holding only their own tables."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("flask")
pytest.importorskip("sqlalchemy")

from flask import Flask  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from library import meal_plan_routes as routes  # noqa: E402
from library import shopping_cloud  # noqa: E402
from library.db.models import IngredientAlias, ShoppingItem  # noqa: E402
from library.recipe_book_parser import Recipe, recipe_to_markdown  # noqa: E402

DOC = SimpleNamespace(id=1, title="Zupa", tags="przepis,obiad",
                      text_md=recipe_to_markdown(Recipe(title="Zupa", servings="2", ingredients=["300 g dyni"])))
ROW = {"line_no": 1, "raw_text": "300 g dyni", "name": "dynia", "quantity": 300.0, "quantity_max": None, "unit": "g",
       "grams": 300.0, "category": "warzywa i owoce", "variant": "main", "optional": False, "needs_review": False}


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://")
    # meal_plan_entries is created by hand: its foreign key points at documents, absent here.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "create table meal_plan_entries (id integer primary key, date date, meal text, document_id integer,"
            " portions numeric default 1, wege boolean default 0, unique(date, meal))")
        ShoppingItem.__table__.create(connection)
        IngredientAlias.__table__.create(connection)
        connection.exec_driver_sql(
            "create table shopping_dishes (id integer primary key, week date, document_id integer,"
            " portions numeric default 1, wege boolean default 0, unique(week, document_id))")
    session = Session(engine)
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(routes, "load_config", lambda: {})
    monkeypatch.setattr(routes, "_recipes", lambda s, ids: {1: DOC} if 1 in ids else {})
    monkeypatch.setattr(routes, "stored_rows", lambda s, doc_id, lines: [ROW])
    monkeypatch.setattr(routes, "as_dict", lambda row: row)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    yield app.test_client()
    session.close()


def test_plan_a_meal_and_get_its_shopping_list(client):
    slot = {"date": "2027-01-06", "meal": "obiad", "recipe_id": 1}
    plan = client.put("/meal_plan/slot", json=slot).get_json()
    assert plan["week"] == "2027-01-04" and plan["slots"][0]["title"] == "Zupa"

    data = client.get("/shopping_list?week=2027-01-04").get_json()
    assert [(i["name"], i["grams"], i["checked"]) for i in data["items"]] == [("dynia", 150, False)]

    client.put("/shopping_list/item", json={"week": "2027-01-04", "name": "dynia", "checked": True})
    client.put("/shopping_list/item", json={"week": "2027-01-04", "name": "Kawa", "own": True})
    client.put("/shopping_list/alias", json={"alias": "dynia", "canonical": "dynia piżmowa"})
    data = client.get("/shopping_list?week=2027-01-04").get_json()
    assert data["items"][0]["name"] == "dynia piżmowa"
    assert data["own_items"] == [{"name": "kawa", "checked": False}]


def test_recipe_goes_on_the_list_without_a_day(client):
    week = "2027-01-04"
    body = {"week": "2027-01-06", "recipe_id": 1, "portions": 2}
    assert client.put("/shopping_list/dish", json=body).status_code == 200
    client.put("/shopping_list/dish", json={**body, "portions": 4})  # again: replaced, not added up
    data = client.get(f"/shopping_list?week={week}").get_json()
    assert [(i["name"], i["grams"]) for i in data["items"]] == [("dynia", 600)]
    assert [(d["portions"], d["extra_portions"]) for d in data["dishes"]] == [(4, 4)]

    client.put("/meal_plan/slot", json={"date": week, "meal": "obiad", "recipe_id": 1})
    data = client.get(f"/shopping_list?week={week}").get_json()
    assert [(d["portions"], d["extra_portions"]) for d in data["dishes"]] == [(5, 4)]

    client.put("/shopping_list/dish", json={"week": week, "recipe_id": 1, "remove": True})
    assert client.get(f"/shopping_list?week={week}").get_json()["dishes"][0]["extra_portions"] == 0
    for bad in ({"week": week, "recipe_id": 99}, {"week": week}, {"week": week, "recipe_id": 1, "portions": 0}):
        assert client.put("/shopping_list/dish", json=bad).status_code == 400


def test_copy_switch_off_and_reject_bad_input(client):
    client.put("/meal_plan/slot", json={"date": "2027-01-04", "meal": "obiad", "recipe_id": 1})
    copied = client.post("/meal_plan/copy", json={"from": "2027-01-04", "to": "2027-01-11"}).get_json()
    assert [(s["date"], s["recipe_id"]) for s in copied["slots"]] == [("2027-01-11", 1)]
    off = client.put("/meal_plan/slot", json={"date": "2027-01-11", "meal": "obiad", "enabled": False}).get_json()
    assert off["slots"] == []
    for body in ({"date": "x", "meal": "obiad"}, {"date": "2027-01-04", "meal": "brunch"},
                 {"date": "2027-01-04", "meal": "obiad", "recipe_id": 99},
                 {"date": "2027-01-04", "meal": "obiad", "portions": 0}):
        assert client.put("/meal_plan/slot", json=body).status_code == 400


def test_sync_takes_phone_changes_and_sends_the_list(client, monkeypatch):
    client.put("/meal_plan/slot", json={"date": "2027-01-04", "meal": "obiad", "recipe_id": 1})
    body = {"week": "2027-01-04"}
    assert client.post("/shopping_list/sync", json=body).status_code == 400

    changes = {"mapValue": {"fields": {
        "dynia": {"mapValue": {"fields": {"checked": {"booleanValue": True}}}},
        "kawa": {"mapValue": {"fields": {"own": {"booleanValue": True}}}},
    }}}
    calls = []

    class Response:
        def __init__(self, status, data=None, text=""):
            self.status_code, self._data, self.text = status, data, text

        def json(self):
            return self._data

        def raise_for_status(self):
            assert self.status_code < 400

    class Http:
        def get(self, url, timeout):
            return Response(200, {"updateTime": "t", "fields": {"changes": changes}})

        def patch(self, url, params, json, timeout):
            calls.append(json["fields"])
            # The first write loses the race against the phone and is repeated.
            return Response(400, text="FAILED_PRECONDITION") if len(calls) == 1 else Response(200, {})

    key = '{"project_id": "p"}'
    monkeypatch.setattr(routes, "load_config", lambda: {shopping_cloud.CREDENTIALS_KEY: key})
    monkeypatch.setattr(shopping_cloud, "_session", lambda info: Http())
    answer = client.post("/shopping_list/sync", json=body).get_json()

    assert answer == {"status": "success", "taken": 2} and len(calls) == 2
    sent = json.loads(calls[-1]["data"]["stringValue"])
    assert sent["items"] == [{"name": "dynia", "category": "warzywa i owoce", "text": "150 g", "checked": True}]
    assert sent["own_items"] == [{"name": "kawa", "checked": False}]
