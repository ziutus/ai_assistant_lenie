"""Grounded signals about competing accounts and communication techniques."""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
from email.utils import parsedate_to_datetime
from functools import cache

import requests

from library.wikidata_client import API_URL, search_persons

logger = logging.getLogger(__name__)

PUBLIC_TYPES = {"webpage", "link", "youtube", "movie"}
STATUSES = ("proposed", "confirmed", "rejected")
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
SCHEMA = _object({
    "conflicts": {"type": "array", "maxItems": 5, "items": _object({
        "act": _TEXT,
        "versions": {"type": "array", "maxItems": 4, "items": _object({
            "actor": _TEXT, "actor_person": _OPTIONAL, "told_by": _TEXT, "speaker_interest": _OPTIONAL,
            "response_to_other": {"type": "string", "enum": ["denies", "confirms", "does_not_address"]},
            "quote": _TEXT})}})},
    "techniques": {"type": "array", "maxItems": 10, "items": _object({
        "code": {"type": "string", "enum": list(TECHNIQUES)}, "who": _TEXT, "quote": _TEXT, "explanation": _TEXT})},
})
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "version_conflicts", "strict": True, "schema": SCHEMA},
}


def _compact(value: str) -> str:
    """Ignore reader markers, markdown emphasis, typography and whitespace when matching a quote."""
    value = re.sub(r"\[(?:link|img)\d+\]", "", value)
    return re.sub(r"[\W_]+", "", value.casefold())


def parse_answer(raw: str, text: str) -> dict:
    """Keep only grounded versions and techniques; a conflict needs two grounded versions."""
    if not isinstance(raw, str):
        raise ValueError("model answer is not text")
    start = raw.find("{")
    if start < 0:
        raise ValueError("model answer has no JSON object")
    data, _ = json.JSONDecoder().raw_decode(raw[start:])
    if not all(isinstance(data.get(key), list) for key in ("conflicts", "techniques")):
        raise ValueError("model answer is missing the result lists")
    compact_text = _compact(text)

    def grounded(item):
        quote = item.get("quote") if isinstance(item, dict) else None
        needle = _compact(quote) if isinstance(quote, str) else ""
        return len(needle) >= 12 and needle in compact_text

    rejected = 0
    conflicts = []
    for conflict in data["conflicts"]:
        if not isinstance(conflict, dict) or not isinstance(conflict.get("versions"), list):
            rejected += 1
            continue
        versions = [
            v for v in conflict["versions"]
            if grounded(v) and all(v.get(key) is None or isinstance(v[key], str)
                                   for key in ("actor", "actor_person", "told_by", "speaker_interest",
                                               "response_to_other"))
        ]
        rejected += len(conflict["versions"]) - len(versions)
        if len({_compact(v["quote"]) for v in versions}) >= 2:
            conflicts.append({"act": str(conflict.get("act") or ""), "versions": versions})
    techniques = []
    for item in data["techniques"]:
        if (grounded(item) and isinstance(item.get("code"), str) and item["code"] in TECHNIQUES
                and all(isinstance(item.get(key), str) for key in ("who", "explanation"))):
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
    @cache
    def checked_lookup(name):
        try:
            return lookup(name)
        except Exception:
            logger.warning("Wikidata actor lookup failed", exc_info=True)
            return None

    signals = []
    for conflict in conflicts:
        for version in conflict["versions"]:
            name = version.get("actor_person")
            person = checked_lookup(name) if name else None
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


def is_public(document_type: str, is_private: bool) -> bool:
    return document_type in PUBLIC_TYPES and not is_private


def analyze(document: dict, model: str, ask, lookup=wikidata_lookup) -> dict:
    if not is_public(document.get("document_type"), document.get("is_private", False)):
        raise ValueError("document is not public")
    full_text = document.get("text_md") or document.get("text") or ""
    text = full_text[:MAX_TEXT_CHARS]
    if not text.strip():
        raise ValueError("document has no text")
    prompt = PROMPT.format(techniques="\n".join(f"- {code}: {label}" for code, label in TECHNIQUES.items()),
                           title=document.get("title") or "", text=text)
    result = parse_answer(ask(prompt, model), text)
    date, date_field = reference_date(document)
    result["absent_actor"] = absent_actor_signals(result["conflicts"], date, lookup)
    result["reference_date"] = date
    result["reference_date_field"] = date_field
    result["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    result["truncated"] = len(full_text) > MAX_TEXT_CHARS
    return result


def signal_fields(result: dict):
    """Translate grounded results into rows, with the first version's quote anchoring each conflict."""
    for conflict in result["conflicts"]:
        yield dict(kind="version_conflict", code=None, quote=conflict["versions"][0]["quote"], details=conflict)
    for item in result["techniques"]:
        yield dict(kind="technique", code=item["code"], quote=item["quote"],
                   details={key: item[key] for key in ("who", "explanation")})
    for item in result["absent_actor"]:
        yield dict(kind="absent_actor", code=None, quote=item["quote"],
                   details={key: value for key, value in item.items() if key != "quote"})
