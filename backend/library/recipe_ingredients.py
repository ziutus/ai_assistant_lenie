"""Turn recipe ingredient lines into ``recipe_ingredients`` rows: product, amount, unit, grams.

The model splits and names; it never gets to invent an amount. Every number of the answer must be
printed in the source line, otherwise the field stays empty and the row is marked ``needs_review``.

Run inside the backend image::

    python -m library.recipe_ingredients                      # what is pending, no model calls
    python -m library.recipe_ingredients --preview --limit 5  # call the model, print, store nothing
    python -m library.recipe_ingredients --apply              # call the model and store the rows
"""

import argparse
import hashlib
import json
import logging
import re
import sys
from decimal import Decimal

from sqlalchemy import delete, select

from library.ai import ai_ask
from library.db.models import Document, RecipeIngredient
from library.entity_description_batch import supports_structured_output
from library.prompt_templates import resolve_document_analysis_prompt
from library.recipe_routes import RECIPE_TAG, _recipe_conditions, parse_recipe_markdown

logger = logging.getLogger(__name__)

TASK = "recipe_ingredients"
OPERATION = "recipe_ingredients"
MAX_TOKENS = 4000
MAX_CONSECUTIVE_FAILURES = 5

UNITS = (
    "g", "ml", "szt", "łyżka", "łyżeczka", "szklanka", "szczypta", "garść", "pęczek", "ząbek",
    "kromka", "plaster", "puszka", "opakowanie", "listek",
)
CATEGORIES = (
    "warzywa i owoce", "nabiał i jaja", "mięso i wędliny", "ryby", "pieczywo", "produkty sypkie",
    "konserwy i przetwory", "przyprawy i zioła", "oleje i tłuszcze", "orzechy i nasiona", "mrożonki", "inne",
)
VARIANTS = ("main", "alternative", "wege")

_NULLABLE_NUMBER = {"type": ["number", "null"]}
RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": TASK,
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["items"],
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["line", "name", "quantity", "quantity_max", "unit", "grams", "category",
                                     "variant", "optional"],
                        "properties": {
                            "line": {"type": "integer"},
                            "name": {"type": "string"},
                            "quantity": _NULLABLE_NUMBER,
                            "quantity_max": _NULLABLE_NUMBER,
                            "unit": {"type": ["string", "null"], "enum": [*UNITS, None]},
                            "grams": _NULLABLE_NUMBER,
                            "category": {"type": "string", "enum": list(CATEGORIES)},
                            "variant": {"type": "string", "enum": list(VARIANTS)},
                            "optional": {"type": "boolean"},
                        },
                    },
                }
            },
        },
    },
}

_FRACTIONS = {"½": "0.5", "⅓": "0.333", "¼": "0.25", "¾": "0.75", "⅔": "0.667"}
_NUMBER_RE = re.compile(r"(\d+(?:[.,]\d+)?)?\s*([½⅓¼¾⅔])|(\d+)\s*/\s*(\d+)|(\d+(?:[.,]\d+)?)")
_WORD_NUMBERS = {"pół": "0.5", "połowa": "0.5", "połówka": "0.5", "ćwierć": "0.25", "półtora": "1.5",
                 "półtorej": "1.5", "jeden": "1", "jedna": "1", "jedno": "1", "dwa": "2", "dwie": "2", "trzy": "3"}


def ingredient_lines(text_md: str | None) -> list[str]:
    """Ingredient lines of a recipe, without sub-block labels such as "spód"."""
    return [item["text"] for item in parse_recipe_markdown(text_md)["ingredients"] if not item["label"]]


def source_hash(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def numbers_in(line: str) -> set[Decimal]:
    """Every amount printed in the line: digits, fractions, mixed numbers and a few number words."""
    found: set[Decimal] = set()
    for whole, fraction, numerator, denominator, plain in _NUMBER_RE.findall(line):
        if fraction:
            found.add(Decimal((whole or "0").replace(",", ".")) + Decimal(_FRACTIONS[fraction]))
        elif numerator and int(denominator):
            found.add((Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.001")))
        elif plain:
            found.add(Decimal(plain.replace(",", ".")))
    for word in re.findall(r"\w+", line.lower()):
        if word in _WORD_NUMBERS:
            found.add(Decimal(_WORD_NUMBERS[word]))
    return found


def _printed(value, printed: set[Decimal]) -> Decimal | None:
    """``value`` when the line prints it (or it is the implicit single "szczypta soli"), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    number = Decimal(str(value))
    if any(abs(number - candidate) <= Decimal("0.01") for candidate in printed):
        return number
    return number if number == 1 and not printed else None


def _parse_json(raw) -> dict | None:
    if not isinstance(raw, str):
        return None
    start = raw.find("{")
    if start < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(raw[start:])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def build_rows(lines: list[str], data: dict | None) -> list[dict] | None:
    """Checked rows of one recipe, at least one per line; ``None`` when the answer is unusable."""
    if not data or not isinstance(data.get("items"), list):
        return None
    by_line: dict[int, list[dict]] = {}
    for item in data["items"]:
        if isinstance(item, dict) and isinstance(item.get("line"), int) and 1 <= item["line"] <= len(lines):
            by_line.setdefault(item["line"], []).append(item)

    rows: list[dict] = []
    for line_no, raw_text in enumerate(lines, start=1):
        printed = numbers_in(raw_text)
        item_no = 0
        for item in by_line.get(line_no, []):
            name = " ".join(str(item.get("name") or "").split()).lower()[:200]
            if not name:
                continue
            item_no += 1
            reasons = []
            values = {}
            for field in ("quantity", "quantity_max", "grams"):
                values[field] = _printed(item.get(field), printed)
                if item.get(field) is not None and values[field] is None:
                    reasons.append(f"{field}={item[field]} nie występuje w linii")
            unit = item.get("unit") if item.get("unit") in UNITS else None
            if unit == "g" and values["grams"] is None:
                values["grams"] = values["quantity"]
            category = item.get("category") if item.get("category") in CATEGORIES else "inne"
            variant = item.get("variant") if item.get("variant") in VARIANTS else "main"
            # The book marks vegetarian replacements in the line itself; the model often calls them "alternative".
            if variant == "alternative" and "WEGE" in raw_text:
                variant = "wege"
            rows.append({
                "line_no": line_no, "item_no": item_no, "raw_text": raw_text, "name": name, "unit": unit,
                "category": category, "variant": variant, "optional": item.get("optional") is True,
                "needs_review": bool(reasons), "review_reason": "; ".join(reasons)[:200] or None, **values,
            })
        if not item_no:
            # A line the model skipped must stay visible on the shopping list, as printed.
            rows.append({
                "line_no": line_no, "item_no": 1, "raw_text": raw_text, "name": raw_text.lower()[:200],
                "quantity": None, "quantity_max": None, "unit": None, "grams": None, "category": "inne",
                "variant": "main", "optional": False, "needs_review": True,
                "review_reason": "model pominął tę linię",
            })
    return rows


def extract(title: str, lines: list[str], *, model: str, document_id: int) -> tuple[list[dict], str]:
    """One model call for one recipe; returns ``(rows, prompt label)``. Raises when the answer is unusable."""
    prompt = resolve_document_analysis_prompt(
        TASK,
        title=title,
        lines="\n".join(f"{number}. {line}" for number, line in enumerate(lines, start=1)),
        units=", ".join(UNITS),
        categories=", ".join(CATEGORIES),
    )
    response = ai_ask(
        prompt.user,
        model=model,
        temperature=0.0,
        max_token_count=MAX_TOKENS,
        operation=OPERATION,
        prompt_version=prompt.label,
        document_id=document_id,
        response_format=RESPONSE_SCHEMA if supports_structured_output(model) else None,
    )
    rows = build_rows(lines, _parse_json(response.response_text))
    if rows is None:
        raise ValueError("unusable model answer")
    return rows, prompt.label


def stored_rows(session, document_id: int, lines: list[str]) -> list[RecipeIngredient]:
    """Rows of a recipe, only while they still describe its current ingredient lines."""
    return list(session.execute(
        select(RecipeIngredient)
        .where(RecipeIngredient.document_id == document_id, RecipeIngredient.source_hash == source_hash(lines))
        .order_by(RecipeIngredient.line_no, RecipeIngredient.item_no)
    ).scalars().all())


def as_dict(row: RecipeIngredient) -> dict:
    number = lambda value: None if value is None else float(value)  # noqa: E731
    return {
        "line_no": row.line_no, "raw_text": row.raw_text, "name": row.name, "quantity": number(row.quantity),
        "quantity_max": number(row.quantity_max), "unit": row.unit, "grams": number(row.grams),
        "category": row.category, "variant": row.variant, "optional": row.optional,
        "needs_review": row.needs_review, "review_reason": row.review_reason,
    }


def save(session, document_id: int, rows: list[dict], *, lines: list[str], prompt_version: str, model: str) -> None:
    """Replace the rows of one recipe."""
    session.execute(delete(RecipeIngredient).where(RecipeIngredient.document_id == document_id))
    digest = source_hash(lines)
    session.add_all(
        RecipeIngredient(document_id=document_id, source_hash=digest, prompt_version=prompt_version, model=model, **row)
        for row in rows
    )


def pending(session, document_ids: list[int] | None = None) -> list[tuple[int, str, list[str]]]:
    """Recipes with ingredients but no rows matching their current text."""
    query = select(Document.id, Document.title, Document.text_md).where(*_recipe_conditions(None, False, None))
    if document_ids:
        query = query.where(Document.id.in_(document_ids))
    done = set(session.execute(select(RecipeIngredient.document_id, RecipeIngredient.source_hash)).all())
    result = []
    for doc_id, title, text_md in session.execute(query.order_by(Document.id)).all():
        lines = ingredient_lines(text_md)
        if lines and (doc_id, source_hash(lines)) not in done:
            result.append((doc_id, title or "", lines))
    return result


def run(session, *, model: str, apply: bool, preview: bool, limit: int | None = None,
        document_ids: list[int] | None = None) -> dict:
    """Process pending recipes; each stored recipe is its own transaction, so a run can be resumed."""
    todo = pending(session, document_ids)
    report = {"pending": len(todo), "processed": 0, "rows": 0, "needs_review": 0, "failed": []}
    if not (apply or preview):
        return report
    failures = 0
    for doc_id, title, lines in todo[:limit]:
        try:
            rows, label = extract(title, lines, model=model, document_id=doc_id)
            if apply:
                save(session, doc_id, rows, lines=lines, prompt_version=label, model=model)
                session.commit()
        except Exception:
            session.rollback()
            logger.exception("Ingredients of document %s (%s) failed", doc_id, RECIPE_TAG)
            report["failed"].append(doc_id)
            failures += 1
            if failures >= MAX_CONSECUTIVE_FAILURES:
                break
            continue
        failures = 0
        report["processed"] += 1
        report["rows"] += len(rows)
        report["needs_review"] += sum(row["needs_review"] for row in rows)
        if preview:
            print(f"\n#{doc_id} {title}")
            for row in rows:
                flag = f"  !! {row['review_reason']}" if row["needs_review"] else ""
                print(f"  {row['raw_text']}\n    -> {row['name']} | {row['quantity']} {row['unit'] or ''} | "
                      f"{row['grams']} g | {row['category']} | {row['variant']}{flag}")
    return report


def main(argv: list[str] | None = None) -> int:
    from library.db.engine import get_session
    from library.default_models import DEFAULT_LLM_MODEL

    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="call the model and store the rows")
    mode.add_argument("--preview", action="store_true", help="call the model and print, store nothing")
    parser.add_argument("--limit", type=int, help="process at most this many recipes")
    parser.add_argument("--document-id", type=int, action="append", help="only these recipes (repeatable)")
    parser.add_argument("--model", default=DEFAULT_LLM_MODEL)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    session = get_session()
    try:
        report = run(session, model=args.model, apply=args.apply, preview=args.preview, limit=args.limit,
                     document_ids=args.document_id)
    finally:
        session.close()
    print(f"\nmodel: {args.model}\npending: {report['pending']}, processed: {report['processed']}, "
          f"rows: {report['rows']}, needs review: {report['needs_review']}, failed: {report['failed']}")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
