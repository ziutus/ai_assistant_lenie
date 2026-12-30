"""Sum the ingredients of a week's meal plan into one shopping list (pure functions, no DB).

Only the main product of a line is bought; with "wege" a line's vegetarian replacement takes its place.
Weights are summed where the book prints them; other amounts stay in their own units, never converted.
"""

import re

DEPARTMENTS = (
    "warzywa i owoce", "nabiał i jaja", "mięso i wędliny", "ryby", "pieczywo", "produkty sypkie",
    "konserwy i przetwory", "orzechy i nasiona", "oleje i tłuszcze", "przyprawy i zioła", "mrożonki", "inne",
)

# Spellings of one product seen in the extracted rows. Readers add their own merges (ingredient_aliases).
_VARIANT_NAMES = {
    "pomidory": ("pomidor", "świeży pomidor"),
    "pomidorki koktajlowe": ("pomidorek koktajlowy",),
    "suszone pomidory": ("pomidory suszone", "suszony pomidor", "pomidor suszony"),
    "jajka": ("jajko",),
    "ser feta": ("feta",),
    "ser żółty": ("żółty ser",),
    "ser halloumi": ("halloumi",),
    "brokuły": ("brokuł", "brokuly"),
    "buraki": ("burak",),
    "brzoskwinie": ("brzoskwinia",),
    "oliwki": ("oliwka",),
    "pieczarki": ("pieczarka",),
    "rzodkiewki": ("rzodkiewka",),
    "ogórek": ("ogórki", "ogórek zielony", "zielony ogórek"),
    "ogórek kiszony": ("kiszony ogórek", "kiszone ogórki"),
    "kapusta kiszona": ("kiszona kapusta",),
    "cebula czerwona": ("czerwona cebula",),
    "cebula biała": ("biała cebula",),
    "cebula suszona": ("suszona cebula",),
    "fasola biała": ("biała fasola",),
    "fasola czerwona": ("czerwona fasola",),
    "papryka ostra": ("ostra papryka",),
    "papryka słodka": ("słodka papryka",),
    "papryka wędzona": ("wędzona papryka",),
    "czubryca zielona": ("zielona czubryca",),
    "czubryca czerwona": ("czerwona czubryca",),
    "tofu wędzone": ("wędzone tofu",),
    "sól kłodawska": ("sol kłodawska",),
    "oliwa": ("oliwa z oliwek",),
    "mięta": ("świeża mięta", "listki świeżej mięty"),
    "ciecierzyca": ("ugotowana ciecierzyca",),
    "soczewica": ("ugotowana soczewica",),
}
CANONICAL = {variant: name for name, variants in _VARIANT_NAMES.items() for variant in variants}
# Never bought.
SKIPPED = {"woda", "woda ciepła", "wrząca woda", "wrzątek"}


def canonical_name(name: str, aliases: dict[str, str] | None = None) -> str:
    name = CANONICAL.get(name, name)
    for _ in range(5):  # a reader may merge a name that was already a merge target
        target = (aliases or {}).get(name)
        if not target or target == name:
            break
        name = target
    return name


def servings_count(servings: str | None) -> tuple[float, bool]:
    """``(portions the recipe makes, known)``; volumes such as "300 ml" count as one portion."""
    match = re.search(r"\d+(?:[.,]\d+)?", servings or "")
    if not match or re.search(r"\bml\b", servings):
        return 1.0, bool(match)
    return float(match.group().replace(",", ".")) or 1.0, True


def products_to_buy(rows: list[dict], wege: bool) -> list[dict]:
    """Rows of one recipe that go on the list: main products, or the vegetarian replacement of their line."""
    replaced = {row["line_no"] for row in rows if row["variant"] == "wege"} if wege else set()
    return [
        row for row in rows
        if (row["variant"] == "wege" and row["line_no"] in replaced)
        or (row["variant"] == "main" and row["line_no"] not in replaced)
    ]


def build_list(dishes: list[dict], aliases: dict[str, str] | None = None) -> list[dict]:
    """``dishes``: ``[{"title", "factor", "wege", "rows"}]``; returns products ordered by department and name.

    ``grams`` / ``ml`` are summed weights and volumes, ``units`` the amounts the book gives without a weight,
    ``pieces`` the counts that belong to the weighed part ("450 g, about 3 szt").
    """
    items: dict[str, dict] = {}
    for dish in dishes:
        for row in products_to_buy(dish["rows"], dish["wege"]):
            name = canonical_name(row["name"], aliases)
            if name in SKIPPED:
                continue
            item = items.setdefault(name, {
                "name": name, "category": row["category"], "grams": 0.0, "ml": 0.0, "units": {}, "pieces": {},
                "unquantified": False, "needs_review": False, "optional": True, "sources": [],
            })
            factor = dish["factor"]
            unit = row["unit"]
            quantity = row["quantity_max"] or row["quantity"]
            if unit == "ml" and (quantity or row["grams"]):
                item["ml"] += (quantity or row["grams"]) * factor
            elif row["grams"]:
                item["grams"] += row["grams"] * factor
                if unit and unit != "g" and quantity:
                    item["pieces"][unit] = item["pieces"].get(unit, 0.0) + quantity * factor
            elif unit == "g" and quantity:
                item["grams"] += quantity * factor
            elif unit and quantity:
                item["units"][unit] = item["units"].get(unit, 0.0) + quantity * factor
            else:
                item["unquantified"] = True
            item["needs_review"] |= bool(row["needs_review"])
            item["optional"] &= bool(row["optional"])
            source = {"title": dish["title"], "text": row["raw_text"]}
            if source not in item["sources"]:
                item["sources"].append(source)

    for item in items.values():
        item["grams"] = round(item["grams"]) or None
        item["ml"] = round(item["ml"]) or None
        for key in ("units", "pieces"):
            item[key] = [{"unit": unit, "quantity": round(value, 2)} for unit, value in item[key].items()]

    order = {name: index for index, name in enumerate(DEPARTMENTS)}
    return sorted(items.values(), key=lambda i: (order.get(i["category"], len(order)), i["name"]))
