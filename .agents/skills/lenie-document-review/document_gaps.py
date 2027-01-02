"""List what is missing on the entities of one Lenie document (read-only: GET requests only)."""

import argparse
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

PLACE_TYPES = ("placeName", "geogName")
# A bloc ("Zachód", "Europa") has no country of its own.
TYPES_WITHOUT_COUNTRY = {"country", "state_bloc"}
PUBLIC_TYPES = {"webpage", "link", "youtube", "movie"}
MIN_ANALYSED_CHARS = 500
TEXT_ANALYSES = (("persuasion_analysis", "technik perswazji"), ("pr_analysis", "działań PR"))


def parse_target(arg):
    if re.fullmatch(r"\d+", arg):
        return int(arg), None
    try:
        path = urlsplit(arg).path
    except ValueError:
        path = ""
    match = re.fullmatch(r"/(?:ner|read)/(\d+)(?:/(\d+))?/?", path)
    if match is None or (path.startswith("/read") and match.group(2)):
        raise ValueError("Podaj numer dokumentu, link /ner/<DOC>[/<ROZDZIAŁ>] albo /read/<DOC>.")
    doc_id, chapter = match.groups()
    return int(doc_id), int(chapter) if chapter is not None else None


def _get_json(url, api_key):
    request = Request(url, method="GET")
    request.add_unredirected_header("x-api-key", api_key)
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def make_getter(base_url, api_key):
    def get(path):
        try:
            return _get_json(f"{base_url.rstrip('/')}{path}", api_key)
        except HTTPError as exc:
            exc.close()
            raise RuntimeError(f"HTTP {exc.code} dla GET {path.split('?')[0]}") from None
        except OSError:
            raise RuntimeError(f"Brak połączenia z API dla GET {path.split('?')[0]}") from None
        except ValueError:
            raise RuntimeError(f"Niepoprawna odpowiedź dla GET {path.split('?')[0]}") from None

    return get


def _row(entity, problems):
    return {"id": entity.get("id"), "text": entity.get("text"), "count": entity.get("count"), "problems": problems}


def person_gaps(persons):
    rows = []
    for person in persons:
        problems = []
        if not person.get("person_id"):
            problems.append("brak powiązania z rejestrem")
        else:
            if person.get("confidence") == "manual_review":
                problems.append(f"do weryfikacji (rejestr: {person.get('canonical_name')})")
            if not person.get("person_description"):
                problems.append("brak opisu")
        if problems:
            rows.append(_row(person, problems) | {"person_id": person.get("person_id")})
    return rows


def organization_gaps(organizations, get, errors):
    rows = []
    for organization in organizations:
        if organization.get("is_country"):
            continue
        organization_id = organization.get("organization_id")
        problems = []
        if not organization_id:
            problems.append("brak powiązania z rejestrem")
        else:
            if not organization.get("organization_description"):
                problems.append("brak opisu")
            if not organization.get("organization_type"):
                problems.append("brak typu")
            # website_entities carries only "based_in"; ask for the other relations before calling it missing.
            if (
                not organization.get("organization_countries")
                and organization.get("organization_type") not in TYPES_WITHOUT_COUNTRY
            ):
                try:
                    countries = get(f"/organizations/{organization_id}/countries").get("countries")
                except RuntimeError as exc:
                    errors.append(str(exc))
                    problems.append("państwo: nie sprawdzono")
                else:
                    problems.append("ma państwo, brak siedziby (based_in)" if countries else "brak państwa")
        if problems:
            rows.append(_row(organization, problems) | {"organization_id": organization_id})
    return rows


def _stems(name):
    return {word[:5] for word in re.findall(r"\w+", (name or "").casefold()) if len(word) > 2}


def similar_organizations(organizations):
    """Pairs of rows whose names share most word stems: a hint to check, not proof of a duplicate."""
    pairs = []
    for index, first in enumerate(organizations):
        for second in organizations[index + 1 :]:
            a, b = _stems(first.get("text")), _stems(second.get("text"))
            if len(a & b) >= 2 and len(a & b) / len(a | b) >= 0.6:
                pairs.append([first.get("text"), second.get("text")])
    return pairs


def place_gaps(places):
    rows = []
    for place in places:
        if place.get("is_country") or place.get("pipeline"):
            continue
        status = place.get("place_verification_status")
        if status == "rejected":
            problem = f"odrzucone jako miejsce ({place.get('place_review_reason')}): sprawdź typ"
        elif status == "needs_review":
            problem = f"czeka na potwierdzenie lokalizacji ({place.get('place_review_reason')})"
        elif place.get("lat") is None:
            problem = "brak lokalizacji"
        else:
            continue
        rows.append(_row(place, [problem]))
    return rows


def product_gaps(products, get, errors):
    rows = []
    for product in products:
        try:
            record = get(f"/entity_product?name={quote(product.get('text') or '', safe='')}")
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        if not record.get("description"):
            rows.append(_row(product, ["brak opisu"]))
    return rows


def registry_gaps(rows, key, label):
    return [_row(row, [label]) for row in rows if not row.get(key)]


def analysis_gaps(doc_id, document, get, errors):
    """Whole-document text analyses never run; they exist for public documents only."""
    if document.get("document_type") not in PUBLIC_TYPES or document.get("is_private") is not False:
        return []
    rows = []
    for name, label in TEXT_ANALYSES:
        try:
            record = get(f"/document/{doc_id}/{name}")
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        size = record.get("input") or {}
        if not record.get("latest_analysis") and size.get("characters", 0) >= MIN_ANALYSED_CHARS:
            rows.append(f"brak analizy {label} (/lenie-{name.replace('_', '-')} {doc_id})")
    return rows


def collect(doc_id, chapter, get):
    errors = []
    document = get(f"/website_get?id={doc_id}")
    payload = get(f"/website_entities?id={doc_id}")
    entities = payload.get("entities", {})
    if chapter is not None:
        sections = get(f"/document/{doc_id}/chapter_entities?position={chapter}").get("sections", [])
        section = next((s for s in sections if s.get("position") == chapter), None)
        if section is None or "entities" not in section:
            raise ValueError(f"Nie ma encji dla rozdziału {chapter}.")
        ids = {row.get("id") for rows in section["entities"].values() for row in rows}
        entities = {kind: [row for row in rows if row.get("id") in ids] for kind, rows in entities.items()}

    def part(path, key):
        try:
            rows = get(path).get(key, [])
        except RuntimeError as exc:
            errors.append(str(exc))
            return []
        return [row for row in rows if chapter is None or row.get("chapter_position") == chapter]

    offices = part(f"/document/{doc_id}/offices", "items")
    events = part(f"/document/{doc_id}/events", "events")
    organizations = [row for row in entities.get("orgName", []) if not row.get("is_country")]
    places = [row for kind in PLACE_TYPES for row in entities.get(kind, [])]
    return {
        "doc_id": doc_id,
        "chapter": chapter,
        "title": document.get("title"),
        "byline": document.get("byline"),
        "is_private": document.get("is_private"),
        "entities_checked_at": payload.get("entities_checked_at"),
        "totals": {kind: len(rows) for kind, rows in entities.items() if rows},
        "persons": person_gaps(entities.get("persName", [])),
        "organizations": organization_gaps(organizations, get, errors),
        "similar_organizations": similar_organizations(organizations),
        "places": place_gaps(places),
        "offices": [
            {key: row.get(key) for key in ("id", "phrase", "country_name", "person_name", "person_id", "status")}
            | {"evidence": row.get("evidence")}
            for row in offices
            if row.get("status") == "proposed" or (row.get("status") == "confirmed" and not row.get("person_id"))
        ],
        "products": product_gaps(entities.get("productName", []), get, errors),
        "events": registry_gaps(entities.get("eventName", []), "registry_event", "brak w rejestrze wydarzeń"),
        "timeline": [
            {key: row.get(key) for key in ("id", "date_text", "description")}
            for row in events
            if not row.get("ignored") and not row.get("world_events")
        ],
        "concepts": registry_gaps(entities.get("conceptName", []), "registry_concept", "brak w rejestrze pojęć"),
        "analyses": analysis_gaps(doc_id, document, get, errors),
        "errors": errors,
    }


SECTIONS = (
    ("persons", "Osoby"),
    ("organizations", "Organizacje"),
    ("similar_organizations", "Organizacje o podobnych nazwach (sprawdź duplikat)"),
    ("places", "Miejsca"),
    ("offices", "Stanowiska"),
    ("products", "Produkty"),
    ("events", "Nazwane wydarzenia"),
    ("timeline", "Wpisy osi czasu bez wydarzenia z rejestru"),
    ("concepts", "Pojęcia"),
    ("analyses", "Analizy tekstu"),
    ("errors", "Błędy odczytu (lista braków jest niepełna)"),
)


def _line(item):
    if isinstance(item, str):
        return item
    if isinstance(item, list):
        return " <-> ".join(str(part) for part in item)
    fields = [f"{key}={'; '.join(value) if key == 'problems' else value}" for key, value in item.items() if value]
    return " | ".join(fields)


def render(report):
    scope = "cały dokument" if report["chapter"] is None else f"rozdział {report['chapter']}"
    lines = [
        f"Dokument {report['doc_id']} ({scope}): {report['title']}",
        f"byline={report['byline']} | prywatny={report['is_private']} | NER={report['entities_checked_at']}",
        "Encje: " + ", ".join(f"{kind}={count}" for kind, count in report["totals"].items()),
    ]
    for key, label in SECTIONS:
        if report[key]:
            lines.append(f"\n## {label}: {len(report[key])}")
            lines.extend(f"- {_line(item)}" for item in report[key])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Wypisz braki w encjach jednego dokumentu Lenie.")
    parser.add_argument("target", metavar="DOC_LUB_LINK")
    parser.add_argument("chapter", metavar="CHAPTER", nargs="?", type=int)
    parser.add_argument("--json", action="store_true", help="Wypisz wynik w formacie JSON.")
    parser.add_argument("--base-url", default=os.environ.get("LENIE_BASE_URL") or "http://192.168.200.7:5055")
    args = parser.parse_args(argv)

    try:
        doc_id, chapter = parse_target(args.target)
        api_key = (os.environ.get("LENIE_API_KEY") or "").strip()
        if not api_key:
            raise ValueError("Brak klucza API w zmiennej LENIE_API_KEY.")
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    try:
        chapter = args.chapter if args.chapter is not None else chapter
        report = collect(doc_id, chapter, make_getter(args.base_url, api_key))
    except (RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
