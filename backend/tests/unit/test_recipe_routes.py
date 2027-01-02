from types import SimpleNamespace

import pytest

pytest.importorskip("flask")
pytest.importorskip("sqlalchemy")

from flask import Flask, g, request  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from library import recipe_routes as routes  # noqa: E402
from library.db.models import RecipeRating, User  # noqa: E402
from library.recipe_book_parser import Recipe, recipe_to_markdown  # noqa: E402
from library.recipe_routes import parse_recipe_markdown, split_tags  # noqa: E402


def test_split_tags_handles_empty_and_spaces():
    assert split_tags(None) == []
    assert split_tags("przepis, obiad ,wege,") == ["przepis", "obiad", "wege"]


def test_parse_round_trips_rendered_recipe():
    recipe = Recipe(
        title="Sernik",
        servings="ok. 10",
        nutrition="w porcji ok. 135 kcal, B 12 g/T 5 g/W 12 g",
        notes=["Schłodź przed podaniem."],
        ingredients=["**spód**", "3 żółtka", "160 g fasoli", "**masa**", "400 g sera"],
        method="Zmiksuj.\n\nPiecz 45 minut.",
        occurrences=[{"month": 1, "week": 2, "day": "środa", "meal": "obiad", "page": 100}],
    )
    parsed = parse_recipe_markdown(recipe_to_markdown(recipe))
    assert parsed["servings"] == "ok. 10"
    assert parsed["meals"] == ["obiad"]
    assert parsed["nutrition"] == "w porcji ok. 135 kcal, B 12 g/T 5 g/W 12 g"
    assert parsed["notes"] == ["Schłodź przed podaniem."]
    assert parsed["ingredients"] == [
        {"text": "spód", "label": True},
        {"text": "3 żółtka", "label": False},
        {"text": "160 g fasoli", "label": False},
        {"text": "masa", "label": True},
        {"text": "400 g sera", "label": False},
    ]
    assert parsed["method"] == ["Zmiksuj.", "Piecz 45 minut."]
    assert parsed["menu_slots"] == ["miesiąc I, tydzień 2, środa, obiad"]


def test_parse_empty_text():
    parsed = parse_recipe_markdown(None)
    assert parsed["ingredients"] == [] and parsed["method"] == [] and parsed["servings"] is None


@pytest.fixture
def ratings(monkeypatch):
    """The rating endpoint on an in-memory database; the key's owner is chosen by the ``X-Test-User`` header."""
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        User.__table__.create(connection)
        RecipeRating.__table__.create(connection)
    session = Session(engine)
    session.add_all([User(id=1, username="ala", display_name="Ala"), User(id=2, username="olek")])
    session.commit()
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(routes, "_find_recipe", lambda s, recipe_id: object() if recipe_id == 7 else None)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)

    @app.before_request
    def identify():
        user = request.headers.get("X-Test-User")
        g.auth = SimpleNamespace(kind="user" if user else "service", user_id=int(user) if user else None)

    client = app.test_client()
    yield lambda user, body, recipe=7: client.put(
        f"/recipes/{recipe}/rating", json=body, headers={"X-Test-User": str(user)} if user else {}
    )
    session.close()


def test_each_person_rates_on_their_own_and_an_empty_opinion_disappears(ratings):
    assert ratings(1, {"liked": True}).get_json()["ratings"] == [
        {"user_id": 1, "name": "Ala", "liked": True, "comment": None, "mine": True}
    ]
    both = ratings(2, {"liked": False, "comment": "  za ostre "}).get_json()["ratings"]
    assert [(r["name"], r["liked"], r["comment"], r["mine"]) for r in both] == [
        ("olek", False, "za ostre", True),
        ("Ala", True, None, False),
    ]
    # An absent key stays; clearing both removes the row.
    kept = ratings(2, {"liked": None}).get_json()["ratings"]
    assert [(r["name"], r["liked"], r["comment"]) for r in kept] == [("olek", None, "za ostre"), ("Ala", True, None)]
    left = ratings(2, {"comment": ""}).get_json()["ratings"]
    assert [r["name"] for r in left] == ["Ala"]


def test_rating_needs_a_person_a_recipe_and_sensible_values(ratings):
    assert ratings(None, {"liked": True}).status_code == 403
    assert ratings(1, {"liked": True}, recipe=8).status_code == 404
    for body in ({}, {"liked": 1}, {"comment": 5}, {"comment": "x" * 4001}):
        assert ratings(1, body).status_code == 400
