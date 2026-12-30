"""The plan's and list's endpoints on an in-memory database holding only their own tables."""

from types import SimpleNamespace

import pytest

pytest.importorskip("flask")
pytest.importorskip("sqlalchemy")

from flask import Flask  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from library import meal_plan_routes as routes  # noqa: E402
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
    session = Session(engine)
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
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
