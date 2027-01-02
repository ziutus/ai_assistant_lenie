from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

from library import recipe_ingredients as ri  # noqa: E402
from library.prompt_templates import validate  # noqa: E402


def item(line, name, **values):
    base = {"line": line, "name": name, "quantity": None, "quantity_max": None, "unit": None, "grams": None,
            "category": "inne", "variant": "main", "optional": False}
    return {**base, **values}


def test_numbers_in_reads_fractions_ranges_and_words():
    assert ri.numbers_in("1½ szklanki, 30–50 g, 1/4 cytryny, 2,5 ml, pół cebuli") == {
        Decimal("1.5"), Decimal("30"), Decimal("50"), Decimal("0.25"), Decimal("2.5"), Decimal("0.5")
    }


def test_build_rows_keeps_printed_amounts():
    rows = ri.build_rows(["1 jabłko (150 g)", "300 g kalafiora"], {"items": [
        item(1, "Jabłko", quantity=1, unit="szt", grams=150, category="warzywa i owoce"),
        item(2, "kalafior", quantity=300, unit="g"),
    ]})
    assert [(r["name"], r["quantity"], r["grams"], r["needs_review"]) for r in rows] == [
        ("jabłko", Decimal("1"), Decimal("150"), False),
        ("kalafior", Decimal("300"), Decimal("300"), False),
    ]


def test_build_rows_drops_invented_amounts():
    row = ri.build_rows(["2 jajka"], {"items": [item(1, "jajko", quantity=2, unit="szt", grams=100)]})[0]
    assert row["grams"] is None and row["needs_review"] and "grams=100" in row["review_reason"]


def test_build_rows_keeps_a_skipped_line_and_splits_a_compound_one():
    rows = ri.build_rows(["przyprawy: sól, pieprz", "szczypta imbiru"], {"items": [
        item(1, "sól"), item(1, "pieprz"), item(9, "duch"),
    ]})
    assert [(r["line_no"], r["item_no"], r["name"]) for r in rows] == [
        (1, 1, "sól"), (1, 2, "pieprz"), (2, 1, "szczypta imbiru")
    ]
    assert rows[2]["needs_review"]


def test_build_rows_marks_the_replacement_of_a_wege_line():
    rows = ri.build_rows(["50 g indyka lub W WERSJI WEGE 50 g hummusu"], {"items": [
        item(1, "indyk", quantity=50, unit="g"), item(1, "hummus", quantity=50, unit="g", variant="alternative"),
    ]})
    assert [r["variant"] for r in rows] == ["main", "wege"]


def test_build_rows_rejects_an_unusable_answer():
    assert ri.build_rows(["sól"], None) is None
    assert ri.build_rows(["sól"], {"other": []}) is None


def test_extract_sends_numbered_lines_and_parses_the_answer(monkeypatch):
    seen = {}

    def fake_ai_ask(prompt, **kwargs):
        seen.update(prompt=prompt, **kwargs)
        return SimpleNamespace(response_text='```json\n{"items": [{"line": 1, "name": "sól"}]}\n```')

    monkeypatch.setattr(ri, "ai_ask", fake_ai_ask)
    monkeypatch.setattr(ri, "supports_structured_output", lambda model: False)
    rows, label = ri.extract("Zupa", ["sól"], model="m", document_id=7)
    assert rows[0]["name"] == "sól" and label
    assert "1. sól" in seen["prompt"] and "Zupa" in seen["prompt"]
    assert seen["document_id"] == 7 and seen["prompt_version"] == label


def test_builtin_prompt_validates():
    validate("recipe_ingredients", "recipe_ingredients", None, "{{ title }} {{ lines }} {{ units }} {{ categories }}")
