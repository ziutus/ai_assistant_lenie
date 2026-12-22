"""Prototype: find competing versions of one act and the communication techniques used in the answers.

Read-only. The document comes from ``GET /website_get`` (``LENIE_API_KEY``), usage accounting and external
service events are suppressed and no payload is stored, so nothing is written to the database. The text is sent
to the chosen LLM; only document types in PUBLIC_TYPES are accepted.

The model extracts accounts and techniques with verbatim quotes. Whether a person blamed by one account was still
alive when the text was published is decided by code from Wikidata (P570), never by the model. A result is a
signal for a human, not a verdict that somebody is doing PR.

Run from backend/:  PYTHONPATH=. python -X utf8 imports/detect_version_conflicts.py 11355 [--model ...]
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
from contextlib import ExitStack
from email.utils import parsedate_to_datetime
from pathlib import Path
from unittest.mock import patch

import requests

from library.wikidata_client import API_URL, search_persons

PUBLIC_TYPES = {"webpage", "link", "youtube", "movie"}
MAX_TEXT_CHARS = 30_000
TECHNIQUES = {
    "no_denial": "odpowiedź nie zaprzecza zarzutowi, tylko dodaje inne okoliczności",
    "reframing": "zmiana ramy: mowa o innej, szlachetniejszej sprawie niż ta, której dotyczy zarzut",
    "refusal_to_answer": "odmowa odpowiedzi albo brak odpowiedzi na konkretne pytanie",
    "memory_gap": "zasłanianie się niepamięcią",
    "anonymous_attribution": "wersja oparta na niewymienionym z nazwiska źródle",
    "agentless_wording": "sformułowanie bez sprawcy (np. 'podjęto decyzję', 'doszło do')",
}

PROMPT = """Przeanalizuj artykuł i znajdź sytuacje, w których TEN SAM czyn ma dwie różne wersje co do tego,
kto go zainicjował albo za niego odpowiada, oraz techniki komunikacyjne w odpowiedziach stron, których sprawa dotyczy.

Zasady:
- Używaj wyłącznie tekstu artykułu. Nie dopowiadaj faktów z własnej wiedzy.
- Każdy quote to dosłowny, ciągły fragment artykułu.
- Jeśli nie ma dwóch wersji, zwróć pustą listę conflicts. Zwykłe przytoczenie dwóch opinii o sprawie to nie konflikt.
- response_to_other: "denies" TYLKO gdy ta wersja wprost zaprzecza drugiej ("to nieprawda", "nie żądała");
  "confirms" gdy ją potwierdza; "does_not_address" w każdym innym przypadku. Samo wskazanie innego sprawcy
  to NIE jest zaprzeczenie.
- Po znalezieniu konfliktu sprawdź każdą odpowiedź strony, której dotyczy zarzut, pod kątem no_denial i reframing.
- actor_person: imię i nazwisko (z numerem władcy, np. "Harald V"), jeśli sprawcą jest konkretna osoba, inaczej null.
- speaker_interest: czyich interesów broni podający wersję (np. rzecznik oskarżonej), albo null.

Kody technik:
{techniques}

Zwróć wyłącznie JSON:
{{"conflicts": [{{"act": "czyn, którego dotyczy spór",
  "versions": [{{"actor": "kto według tej wersji", "actor_person": null, "told_by": "kto podaje tę wersję",
                "speaker_interest": null, "response_to_other": "does_not_address", "quote": "..."}}]}}],
 "techniques": [{{"code": "no_denial", "who": "kto jej używa", "quote": "...", "explanation": "jedno zdanie"}}]}}

Tytuł: {title}
Tekst:
{text}"""


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_TEXT, _OPTIONAL = {"type": "string"}, {"type": ["string", "null"]}
RESPONSE_FORMAT = {"type": "json_schema", "json_schema": {"name": "version_conflicts", "strict": True, "schema": _object({
    "conflicts": {"type": "array", "maxItems": 5, "items": _object({
        "act": _TEXT,
        "versions": {"type": "array", "maxItems": 4, "items": _object({
            "actor": _TEXT, "actor_person": _OPTIONAL, "told_by": _TEXT, "speaker_interest": _OPTIONAL,
            "response_to_other": {"type": "string", "enum": ["denies", "confirms", "does_not_address"]},
            "quote": _TEXT})}})},
    "techniques": {"type": "array", "maxItems": 10, "items": _object({
        "code": {"type": "string", "enum": list(TECHNIQUES)}, "who": _TEXT, "quote": _TEXT, "explanation": _TEXT})},
})}}


def _compact(value: str) -> str:
    """Ignore reader markers, markdown emphasis, typography and whitespace when matching a quote."""
    value = re.sub(r"\[(?:link|img)\d+\]", "", value)
    return re.sub(r"[\W_]+", "", value.casefold())


def is_grounded(quote: str, text: str) -> bool:
    needle = _compact(quote or "")
    return len(needle) >= 12 and needle in _compact(text)


def parse_answer(raw: str, text: str) -> dict:
    """Keep only grounded versions and techniques; a conflict needs two grounded versions."""
    start = raw.find("{")
    if start < 0:
        raise ValueError("model answer has no JSON object")
    data, _ = json.JSONDecoder().raw_decode(raw[start:])
    rejected = 0
    conflicts = []
    for conflict in data.get("conflicts") or []:
        versions = [v for v in conflict.get("versions") or [] if is_grounded(v.get("quote"), text)]
        rejected += len(conflict.get("versions") or []) - len(versions)
        if len(versions) >= 2:
            conflicts.append({"act": str(conflict.get("act") or ""), "versions": versions})
    techniques = []
    for item in data.get("techniques") or []:
        if item.get("code") in TECHNIQUES and is_grounded(item.get("quote"), text):
            techniques.append(item)
        else:
            rejected += 1
    return {"conflicts": conflicts, "techniques": techniques, "rejected": rejected}


def parse_wikidata_date(value: str, precision: int) -> datetime.date | None:
    """Latest day a Wikidata time can mean, so that 'died before publication' is never claimed too early."""
    match = re.fullmatch(r"\+(\d{4})-(\d{2})-(\d{2})T.*", value or "")
    if not match or precision < 9:
        return None
    year, month, day = (int(part) for part in match.groups())
    if precision >= 11:
        return datetime.date(year, month, day)
    if precision == 10 and month < 12:
        return datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
    return datetime.date(year, 12, 31)


def death_date(qid: str, user_agent: str = "lenie-ai-prototype/0.1") -> datetime.date | None:
    response = requests.get(API_URL, params={"action": "wbgetentities", "ids": qid, "props": "claims",
                                             "format": "json"},
                            headers={"User-Agent": user_agent}, timeout=15)
    response.raise_for_status()
    try:
        value = response.json()["entities"][qid]["claims"]["P570"][0]["mainsnak"]["datavalue"]["value"]
        return parse_wikidata_date(value["time"], value["precision"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def absent_actor_signals(conflicts: list[dict], reference: datetime.date, lookup) -> list[dict]:
    """One version blames a person who was already dead when the text appeared. ``lookup(name)`` -> dict|None."""
    signals = []
    for conflict in conflicts:
        for version in conflict["versions"]:
            name = version.get("actor_person")
            person = lookup(name) if name else None
            if person and person.get("died") and person["died"] < reference:
                signals.append({"act": conflict["act"], "person": person["label"], "qid": person["qid"],
                                "description": person["description"], "died": person["died"].isoformat(),
                                "reference_date": reference.isoformat(), "told_by": version.get("told_by"),
                                "speaker_interest": version.get("speaker_interest"), "quote": version["quote"]})
    return signals


def wikidata_lookup(name: str) -> dict | None:
    """First Wikidata human for the name; the report prints QID and description so a human can check the match."""
    candidates = search_persons(name)
    if not candidates:
        return None
    person = candidates[0]
    return {**person, "died": death_date(person["qid"])}


def fetch_document(doc_id: int, base_url: str) -> dict:
    response = requests.get(f"{base_url}/website_get", params={"id": doc_id},
                            headers={"x-api-key": os.environ["LENIE_API_KEY"]}, timeout=30)
    response.raise_for_status()
    return response.json()


def parse_document_date(value: str) -> datetime.date:
    """ISO dates, or the RFC 822 form Flask uses for datetimes in the REST answer."""
    try:
        return datetime.date.fromisoformat(value[:10])
    except ValueError:
        return parsedate_to_datetime(value).date()


def reference_date(document: dict) -> tuple[datetime.date, str]:
    for field in ("published_on", "ingested_at", "created_at"):
        if document.get(field):
            return parse_document_date(str(document[field])), field
    return datetime.date.today(), "today"


def analyze(document: dict, model: str, ask, lookup=wikidata_lookup) -> dict:
    if document.get("document_type") not in PUBLIC_TYPES:
        raise ValueError(f"document type {document.get('document_type')!r} is not public enough to send to a model")
    text = (document.get("text_md") or document.get("text") or "")[:MAX_TEXT_CHARS]
    if not text.strip():
        raise ValueError("document has no text")
    prompt = PROMPT.format(techniques="\n".join(f"- {code}: {label}" for code, label in TECHNIQUES.items()),
                           title=document.get("title") or "", text=text)
    result = parse_answer(ask(prompt, model), text)
    date, date_field = reference_date(document)
    result["absent_actor"] = absent_actor_signals(result["conflicts"], date, lookup)
    result["reference_date_field"] = date_field
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("doc_ids", type=int, nargs="*")
    parser.add_argument("--file", action="append", default=[], help="document JSON saved earlier (no API call)")
    parser.add_argument("--model", action="append", help="repeat to compare models")
    parser.add_argument("--base-url", default="http://192.168.200.7:5055")
    args = parser.parse_args()

    from library.ai import ai_ask
    from library.default_models import BIELIK_MODEL

    usage = []

    def ask(prompt: str, model: str) -> str:
        response = ai_ask(prompt, model, temperature=0.1, max_token_count=4000, store_payload=False,
                          operation="version_conflict_prototype", response_format=RESPONSE_FORMAT)
        usage.append((response.prompt_tokens, response.completion_tokens))
        return response.response_text

    with ExitStack() as stack:
        stack.enter_context(patch("library.external_service_events.record_external_service_event"))
        stack.enter_context(patch("library.ai._record_usage", return_value=None))
        documents = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.file]
        documents += [fetch_document(doc_id, args.base_url) for doc_id in args.doc_ids]
        for document in documents:
            for model in args.model or [BIELIK_MODEL]:
                try:
                    result = analyze(document, model, ask)
                except Exception as error:  # one bad model answer must not stop the comparison
                    result = {"error": f"{type(error).__name__}: {error}"}
                print(json.dumps({"doc_id": document.get("id"), "title": document.get("title"), "model": model,
                                  "tokens": usage[-1] if usage else None, **result}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
