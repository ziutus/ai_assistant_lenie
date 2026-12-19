"""Read the stored person entities of one Lenie chapter."""

import argparse
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def parse_target(arg):
    if re.fullmatch(r"\d+", arg):
        return int(arg), None

    try:
        path = urlsplit(arg).path
    except ValueError:
        path = ""
    match = re.fullmatch(r"/ner/(\d+)(?:/(\d+))?/?", path)
    if match is None:
        raise ValueError("Podaj numer dokumentu lub link /ner/<DOC>/<ROZDZIAŁ>.")
    doc_id, chapter = match.groups()
    return int(doc_id), int(chapter) if chapter is not None else None


def _get_json(url, api_key):
    request = Request(url, method="GET")
    request.add_unredirected_header("x-api-key", api_key)
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch_chapter_entities(base_url, doc_id, chapter, api_key):
    document_url = f"{base_url.rstrip('/')}/document/{doc_id}"
    try:
        try:
            return _get_json(f"{document_url}/chapter_entities?position={chapter}", api_key)
        except HTTPError as exc:
            if exc.code != 400:
                raise
            exc.close()
            # Lenie can reject an unknown position before returning any sections.
            return _get_json(f"{document_url}/chapter_sections", api_key)
    except HTTPError as exc:
        exc.close()
        messages = {
            400: "API odrzuciło żądanie dotyczące rozdziału.",
            401: "API nie uwierzytelniło żądania.",
            403: "Brak uprawnień do odczytu rozdziału.",
            404: "Nie znaleziono dokumentu lub endpointu API.",
        }
        fallback = "Błąd serwera API." if 500 <= exc.code < 600 else "Błąd żądania do API."
        raise RuntimeError(f"HTTP {exc.code}: {messages.get(exc.code, fallback)}") from None
    except OSError:
        raise RuntimeError("Nie udało się połączyć z API lub odczytać odpowiedzi.") from None
    except ValueError:
        raise RuntimeError("Nieprawidłowy adres API lub niepoprawna odpowiedź JSON.") from None


def select_persons(payload, chapter):
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise ValueError("API nie potwierdziło powodzenia odczytu rozdziału.")

    sections = payload.get("sections", [])
    section = next((section for section in sections if section["position"] == chapter), None)
    if section is None:
        positions = ", ".join(str(section["position"]) for section in sections) or "brak"
        raise ValueError(f"Nie ma rozdziału {chapter}. Dostępne numery rozdziałów: {positions}.")
    if payload.get("has_entities") is False:
        raise ValueError("Dokument nie ma zapisanych encji.")
    if "entities" not in section:
        raise ValueError("API odrzuciło żądanie dotyczące encji rozdziału.")

    persons = section["entities"].get("persName", [])
    return section["type"], sorted(persons, key=lambda person: (-person["count"], person["text"].casefold()))


def render_table(doc_id, chapter, chapter_type, persons):
    columns = ("id", "text", "count", "chapter_variants", "person_id", "canonical_name", "confidence")
    lines = [f"Dokument {doc_id}, rozdział {chapter} ({chapter_type}): {len(persons)} osób", " | ".join(columns)]
    for person in persons:
        fields = dict(person)
        fields["chapter_variants"] = ", ".join(person.get("chapter_variants") or []) or None
        lines.append(" | ".join(str(fields[column]) if fields.get(column) is not None else "-" for column in columns))
    lines.append("Liczby to wzmianki w tym rozdziale. Pole id to identyfikator wiersza encji używany przy zapisach.")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Wyświetl osoby znalezione w jednym rozdziale dokumentu Lenie.")
    parser.add_argument("target", metavar="DOC_LUB_LINK")
    parser.add_argument("chapter", metavar="CHAPTER", nargs="?")
    parser.add_argument("--json", action="store_true", help="Wypisz wynik w formacie JSON.")
    parser.add_argument("--base-url", default=os.environ.get("LENIE_BASE_URL") or "http://192.168.200.7:5055")
    args = parser.parse_args(argv)

    try:
        doc_id, chapter = parse_target(args.target)
        if args.chapter is not None:
            if not re.fullmatch(r"\d+", args.chapter):
                raise ValueError("Numer rozdziału musi być nieujemną liczbą całkowitą.")
            chapter = int(args.chapter)
        if chapter is None:
            raise ValueError("Podaj numer rozdziału w linku lub jako drugi argument.")
        api_key = os.environ.get("LENIE_API_KEY")
        if not api_key or not api_key.strip():
            raise ValueError("Brak klucza API w zmiennej LENIE_API_KEY.")
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    try:
        payload = fetch_chapter_entities(args.base_url, doc_id, chapter, api_key)
        chapter_type, persons = select_persons(payload, chapter)
    except (RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.json:
        result = {"doc_id": doc_id, "chapter": chapter, "type": chapter_type, "persons": persons}
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(render_table(doc_id, chapter, chapter_type, persons))
    return 0


if __name__ == "__main__":
    sys.exit(main())
