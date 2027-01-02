"""Flask blueprint: the household's weekly meal plan and the shopping list computed from it.

One plan per week (a single household user). A row of ``meal_plan_entries`` is a meal that is switched on;
its recipe may still be empty. ``<week>`` is any date of the week, stored and answered as its Monday.
"""

import datetime
import logging
import re

from flask import Blueprint, jsonify, request
from sqlalchemy import delete, select

from library import deploy_slot
from library import shopping_cloud
from library.config_loader import load_config
from library.db.engine import get_scoped_session
from library.db.models import Document, IngredientAlias, MealPlanEntry, ShoppingDish, ShoppingItem
from library.recipe_ingredients import as_dict, ingredient_lines, stored_rows
from library.recipe_routes import (
    MEAL_TAGS, _recipe_conditions, parse_recipe_markdown, reader_id, recipe_ratings, split_tags,
)
from library.shopping_list import build_list, canonical_name, servings_count

bp = Blueprint("meal_plan", __name__)
logger = logging.getLogger(__name__)

DAYS = ("poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela")
_BOOK_MEALS = {
    "śniadanie": "śniadanie", "II śniadanie": "drugie-śniadanie", "obiad": "obiad",
    "podwieczorek": "podwieczorek", "kolacja": "kolacja",
}
_BOOK_MONTHS = ("I", "II", "III")


class BadRequest(ValueError):
    pass


@bp.errorhandler(BadRequest)
def _bad_request(error):
    return jsonify({"status": "error", "message": str(error)}), 400


def _date(value) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise BadRequest("date must be YYYY-MM-DD") from exc


def _monday(value) -> datetime.date:
    day = _date(value)
    return day - datetime.timedelta(days=day.weekday())


def _body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("JSON object expected")
    return data


def _portions(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 20:
        raise BadRequest("portions must be a number between 0 and 20")
    return value


def _entries(session, week: datetime.date) -> list[MealPlanEntry]:
    return list(session.execute(
        select(MealPlanEntry).where(MealPlanEntry.date >= week, MealPlanEntry.date < week + datetime.timedelta(days=7))
    ).scalars().all())


def _recipes(session, ids) -> dict[int, Document]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    query = select(Document).where(Document.id.in_(ids), *_recipe_conditions(None, False, None))
    return {doc.id: doc for doc in session.execute(query).scalars().all()}


def _week_payload(session, week: datetime.date) -> dict:
    entries = _entries(session, week)
    recipes = _recipes(session, [e.document_id for e in entries])
    slots = []
    for entry in sorted(entries, key=lambda e: (e.date, list(MEAL_TAGS).index(e.meal))):
        doc = recipes.get(entry.document_id)
        slots.append({
            "date": entry.date.isoformat(), "meal": entry.meal, "recipe_id": entry.document_id if doc else None,
            "title": doc.title if doc else None, "portions": float(entry.portions), "wege": entry.wege,
            "has_wege": bool(doc) and "wege" in split_tags(doc.tags),
        })
    return {
        "status": "success", "week": week.isoformat(), "slots": slots,
        "meals": [{"tag": tag, "label": label} for tag, label in MEAL_TAGS.items()],
    }


@bp.route("/meal_plan", methods=["GET"])
def get_plan():
    week = _monday(request.args.get("week") or datetime.date.today().isoformat())
    return jsonify(_week_payload(get_scoped_session(), week))


@bp.route("/meal_plan/recipes", methods=["GET"])
def plan_recipes():
    """Every recipe as ``{id, title, meals, liked}`` for the pickers of the grid; ``liked`` is the caller's."""
    session, user_id = get_scoped_session(), reader_id()
    rows = session.execute(
        select(Document.id, Document.title, Document.tags)
        .where(*_recipe_conditions(None, False, None)).order_by(Document.title)
    ).all()
    mine = {
        document_id: ratings[0]["liked"]
        for document_id, ratings in recipe_ratings(session, [row.id for row in rows], user_id).items()
        if ratings[0]["mine"]
    }
    return jsonify({"status": "success", "recipes": [
        {"id": row.id, "title": row.title, "meals": [t for t in split_tags(row.tags) if t in MEAL_TAGS],
         "liked": mine.get(row.id)}
        for row in rows
    ]})


@bp.route("/meal_plan/slot", methods=["PUT"])
def put_slot():
    """Switch a meal on or off and set its recipe, portions and variant; absent keys stay as they are."""
    data = _body()
    day = _date(data.get("date"))
    meal = data.get("meal")
    if meal not in MEAL_TAGS:
        raise BadRequest(f"meal must be one of {', '.join(MEAL_TAGS)}")
    session = get_scoped_session()
    entry = session.execute(
        select(MealPlanEntry).where(MealPlanEntry.date == day, MealPlanEntry.meal == meal)
    ).scalar_one_or_none()
    if data.get("enabled") is False:
        if entry:
            session.delete(entry)
    else:
        if entry is None:
            entry = MealPlanEntry(date=day, meal=meal, portions=1, wege=False)
            session.add(entry)
        if "recipe_id" in data:
            recipe_id = data["recipe_id"]
            if recipe_id is not None and (not isinstance(recipe_id, int) or recipe_id not in _recipes(session, [recipe_id])):
                raise BadRequest("unknown recipe")
            entry.document_id = recipe_id
        if "portions" in data:
            entry.portions = _portions(data["portions"])
        if "wege" in data:
            entry.wege = bool(data["wege"])
    session.commit()
    return jsonify(_week_payload(session, _monday(day.isoformat())))


@bp.route("/meal_plan/copy", methods=["POST"])
def copy_week():
    """Replace the week ``to`` with the meals of the week ``from``."""
    data = _body()
    source, target = _monday(data.get("from")), _monday(data.get("to"))
    if source == target:
        raise BadRequest("from and to are the same week")
    session = get_scoped_session()
    rows = _entries(session, source)
    if not rows:
        raise BadRequest("Tydzień źródłowy jest pusty")
    for entry in _entries(session, target):
        session.delete(entry)
    session.flush()
    shift = target - source
    session.add_all(
        MealPlanEntry(date=e.date + shift, meal=e.meal, document_id=e.document_id, portions=e.portions, wege=e.wege)
        for e in rows
    )
    session.commit()
    return jsonify(_week_payload(session, target))


def book_week(recipes: list[tuple[int, str]], month: int, week: int) -> dict[tuple[int, str], int]:
    """``{(weekday, meal): recipe id}`` of one week of the book's meal plan, from the recipes' own slots."""
    wanted = (f"miesiąc {_BOOK_MONTHS[month - 1]}", f"tydzień {week}")
    result: dict[tuple[int, str], int] = {}
    for recipe_id, text_md in recipes:
        for slot in parse_recipe_markdown(text_md)["menu_slots"]:
            parts = [part.strip() for part in slot.split(",")]
            if len(parts) != 4 or (parts[0], parts[1]) != wanted or parts[3] not in _BOOK_MEALS:
                continue
            days = [DAYS.index(d) for d in re.split(r"\s*[–-]\s*", parts[2].lower()) if d in DAYS]
            if not days:
                continue
            for day in range(days[0], days[-1] + 1):
                result.setdefault((day, _BOOK_MEALS[parts[3]]), recipe_id)
    return result


@bp.route("/meal_plan/fill", methods=["POST"])
def fill_from_book():
    """Put one week of the book's plan into the meals that are switched on."""
    data = _body()
    target = _monday(data.get("week"))
    month, number = data.get("month"), data.get("book_week")
    if month not in (1, 2, 3) or number not in (1, 2, 3, 4):
        raise BadRequest("month must be 1-3 and book_week 1-4")
    session = get_scoped_session()
    entries = _entries(session, target)
    if not entries:
        raise BadRequest("Najpierw włącz posiłki, które chcesz zaplanować")
    recipes = session.execute(
        select(Document.id, Document.text_md).where(*_recipe_conditions(None, False, None)).order_by(Document.id)
    ).all()
    plan = book_week([(r.id, r.text_md) for r in recipes], month, number)
    filled = 0
    for entry in entries:
        recipe_id = plan.get((entry.date.weekday(), entry.meal))
        if recipe_id:
            entry.document_id = recipe_id
            filled += 1
    session.commit()
    return jsonify({**_week_payload(session, target), "filled": filled, "missing": len(entries) - filled})


def _aliases(session) -> dict[str, str]:
    return {row.alias: row.canonical for row in session.execute(select(IngredientAlias)).scalars().all()}


@bp.route("/shopping_list", methods=["GET"])
def get_shopping_list():
    week = _monday(request.args.get("week") or datetime.date.today().isoformat())
    cloud = bool(deploy_slot.shopping_cloud_key(load_config()))
    return jsonify({**_shopping_payload(get_scoped_session(), week), "cloud": cloud})


def _shopping_payload(session, week: datetime.date) -> dict:
    entries = [e for e in _entries(session, week) if e.document_id]
    extras = list(session.execute(select(ShoppingDish).where(ShoppingDish.week == week)).scalars().all())
    recipes = _recipes(session, [e.document_id for e in [*entries, *extras]])
    aliases = _aliases(session)
    dishes: dict[tuple[int, bool], dict] = {}
    for entry in [*entries, *extras]:
        doc = recipes.get(entry.document_id)
        if doc is None:
            continue
        servings = parse_recipe_markdown(doc.text_md)["servings"]
        dish = dishes.setdefault((doc.id, entry.wege), {
            "id": doc.id, "title": doc.title, "wege": entry.wege, "servings": servings, "portions": 0.0,
            "extra_portions": 0.0,  # the part added straight to the list, without a day
        })
        dish["portions"] += float(entry.portions)
        if isinstance(entry, ShoppingDish):
            dish["extra_portions"] += float(entry.portions)

    missing = []
    for dish in dishes.values():
        makes, known = servings_count(dish["servings"])
        dish["factor"] = dish["portions"] / makes
        dish["servings_known"] = known
        doc = recipes[dish["id"]]
        dish["rows"] = [as_dict(row) for row in stored_rows(session, doc.id, ingredient_lines(doc.text_md))]
        if not dish["rows"]:
            missing.append({"id": doc.id, "title": doc.title})

    marks = list(session.execute(select(ShoppingItem).where(ShoppingItem.week == week)).scalars().all())
    checked = {m.name for m in marks if m.checked}
    items = build_list(list(dishes.values()), aliases)
    for item in items:
        item["checked"] = item["name"] in checked
    return {
        "status": "success", "week": week.isoformat(), "items": items,
        "own_items": [{"name": m.name, "checked": m.checked} for m in marks if m.own],
        "dishes": [{k: v for k, v in d.items() if k != "rows"} for d in dishes.values()],
        "missing": missing,
        "aliases": [{"alias": a, "canonical": c} for a, c in sorted(aliases.items())],
    }


def _apply_phone_changes(session, week: datetime.date, changes: dict) -> None:
    """Ticks, own items and removals recorded by the phone page."""
    rows = {m.name: m for m in session.execute(select(ShoppingItem).where(ShoppingItem.week == week)).scalars().all()}
    for raw, change in changes.items():
        name = " ".join(str(raw).split()).lower()
        if not 0 < len(name) <= 200 or not isinstance(change, dict):
            continue
        row = rows.get(name)
        if change.get("removed"):
            if row:
                session.delete(row)
            continue
        if row is None:
            row = rows[name] = ShoppingItem(week=week, name=name, checked=False, own=False)
            session.add(row)
        if "checked" in change:
            row.checked = bool(change["checked"])
        if change.get("own"):
            row.own = True
    session.commit()


@bp.route("/shopping_list/sync", methods=["POST"])
def sync_with_phone():
    """Take over what was ticked on the phone and send it the current list of the week."""
    week = _monday(_body().get("week"))
    key = deploy_slot.shopping_cloud_key(load_config())
    if not key:
        raise BadRequest("Wysyłka na telefon nie jest skonfigurowana")
    session = get_scoped_session()
    try:
        taken = shopping_cloud.sync(
            week.isoformat(), key,
            lambda changes: _apply_phone_changes(session, week, changes),
            lambda: _shopping_payload(session, week),
        )
    except shopping_cloud.ShoppingCloudError:  # its only case: the phone kept changing the list
        session.rollback()
        logger.exception("shopping list sync failed")
        message = "Lista zmieniała się na telefonie w trakcie wysyłania, spróbuj ponownie"
        return jsonify({"status": "error", "message": message}), 502
    except Exception:  # network, permissions, a bad key: details go to the log only
        session.rollback()
        logger.exception("shopping list sync failed")
        message = "Nie udało się wysłać listy do Google Cloud, szczegóły w logach backendu"
        return jsonify({"status": "error", "message": message}), 502
    return jsonify({"status": "success", "taken": taken})


def _name(value) -> str:
    name = " ".join(str(value or "").split()).lower()
    if not 0 < len(name) <= 200:
        raise BadRequest("name must have 1-200 characters")
    return name


@bp.route("/shopping_list/item", methods=["PUT"])
def put_shopping_item():
    """Tick a product (``checked``), add an own item (``own: true``) or remove one (``remove: true``)."""
    data = _body()
    week, name = _monday(data.get("week")), _name(data.get("name"))
    session = get_scoped_session()
    row = session.execute(
        select(ShoppingItem).where(ShoppingItem.week == week, ShoppingItem.name == name)
    ).scalar_one_or_none()
    if data.get("remove"):
        if row:
            session.delete(row)
    else:
        if row is None:
            row = ShoppingItem(week=week, name=name, checked=False, own=False)
            session.add(row)
        if "checked" in data:
            row.checked = bool(data["checked"])
        if data.get("own"):
            row.own = True
    session.commit()
    return jsonify({"status": "success"})


@bp.route("/shopping_list/dish", methods=["PUT"])
def put_shopping_dish():
    """Put a recipe on the week's list without planning it (``portions``, ``wege``), or take it off (``remove``)."""
    data = _body()
    week, recipe_id = _monday(data.get("week")), data.get("recipe_id")
    if not isinstance(recipe_id, int):
        raise BadRequest("unknown recipe")
    session = get_scoped_session()
    row = session.execute(
        select(ShoppingDish).where(ShoppingDish.week == week, ShoppingDish.document_id == recipe_id)
    ).scalar_one_or_none()
    if data.get("remove"):
        if row:
            session.delete(row)
    else:
        if recipe_id not in _recipes(session, [recipe_id]):
            raise BadRequest("unknown recipe")
        portions = _portions(data.get("portions", 1))
        if row is None:
            row = ShoppingDish(week=week, document_id=recipe_id)
            session.add(row)
        row.portions, row.wege = portions, bool(data.get("wege"))
    session.commit()
    return jsonify({"status": "success"})


@bp.route("/shopping_list/alias", methods=["PUT"])
def put_alias():
    """Merge the product ``alias`` into ``canonical``; an empty ``canonical`` undoes the merge."""
    data = _body()
    alias = _name(data.get("alias"))
    session = get_scoped_session()
    session.execute(delete(IngredientAlias).where(IngredientAlias.alias == alias))
    if data.get("canonical"):
        canonical = canonical_name(_name(data["canonical"]), _aliases(session))
        if canonical == alias:
            raise BadRequest("Nie można scalić produktu z samym sobą")
        session.add(IngredientAlias(alias=alias, canonical=canonical))
    session.commit()
    return jsonify({"status": "success"})
