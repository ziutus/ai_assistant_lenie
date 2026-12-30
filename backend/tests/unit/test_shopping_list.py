import pytest

pytest.importorskip("flask")
pytest.importorskip("sqlalchemy")

from library.meal_plan_routes import book_week  # noqa: E402
from library.recipe_book_parser import Recipe, recipe_to_markdown  # noqa: E402
from library.shopping_list import build_list, canonical_name, servings_count  # noqa: E402


def row(name, line=1, **values):
    base = {"line_no": line, "raw_text": name, "name": name, "quantity": None, "quantity_max": None, "unit": None,
            "grams": None, "category": "inne", "variant": "main", "optional": False, "needs_review": False}
    return {**base, **values}


def dish(rows, factor=1.0, wege=False, title="Danie"):
    return {"title": title, "factor": factor, "wege": wege, "rows": rows}


def test_sums_grams_across_dishes_and_scales_by_factor():
    items = build_list([
        dish([row("por", quantity=1, unit="szt", grams=100)], factor=0.5),
        dish([row("por", quantity=2, unit="szt", grams=200)], title="Inne"),
    ])
    assert items[0]["grams"] == 250
    assert items[0]["pieces"] == [{"unit": "szt", "quantity": 2.5}]
    assert [s["title"] for s in items[0]["sources"]] == ["Danie", "Inne"]


def test_keeps_amounts_without_a_weight_in_their_units():
    item = build_list([dish([
        row("oliwa", 1, quantity=2, unit="łyżka"), row("oliwa", 2, quantity=1, unit="łyżeczka"),
        row("oliwa", 3, quantity=50, unit="ml"), row("oliwa", 4),
    ])])[0]
    assert item["units"] == [{"unit": "łyżka", "quantity": 2}, {"unit": "łyżeczka", "quantity": 1}]
    assert item["ml"] == 50 and item["unquantified"]


def test_skips_alternatives_and_water_and_switches_to_wege():
    rows = [row("indyk", 1, grams=50), row("hummus", 1, grams=50, variant="wege"),
            row("parmezan", 2, variant="alternative"), row("woda", 3)]
    assert [i["name"] for i in build_list([dish(rows)])] == ["indyk"]
    assert [i["name"] for i in build_list([dish(rows, wege=True)])] == ["hummus"]


def test_merges_known_and_reader_aliases():
    assert canonical_name("pomidor") == "pomidory"
    assert canonical_name("feta", {"ser feta": "ser"}) == "ser"
    items = build_list([dish([row("jajko", 1, quantity=1, unit="szt"), row("jajka", 2, quantity=2, unit="szt")])])
    assert [(i["name"], i["units"]) for i in items] == [("jajka", [{"unit": "szt", "quantity": 3}])]


@pytest.mark.parametrize("value,expected", [("2", (2.0, True)), ("ok. 10", (10.0, True)), ("300 ml", (1.0, True)),
                                            (None, (1.0, False))])
def test_servings_count(value, expected):
    assert servings_count(value) == expected


def test_book_week_spreads_a_two_day_slot():
    recipe = Recipe(title="Zupa", ingredients=["sól"], occurrences=[
        {"month": 1, "week": 2, "day": "poniedziałek – wtorek", "meal": "II śniadanie"},
        {"month": 2, "week": 2, "day": "niedziela", "meal": "obiad"},
    ])
    plan = book_week([(5, recipe_to_markdown(recipe))], 1, 2)
    assert plan == {(0, "drugie-śniadanie"): 5, (1, "drugie-śniadanie"): 5}
