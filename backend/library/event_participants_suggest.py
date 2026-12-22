"""LLM proposal of the registry form fields of one timeline entry: kind, title, countries with their roles.

A short, cheap call over closed lists: the model chooses among the countries the document and the entry
already point to, the roles of ``geopolitics_service.ROLES`` and the kinds of ``geo_event_kinds``. Nothing is
stored: the answer fills the "Do rejestru wydarzeń" form and a person confirms it with "Dodaj". Every slug, role
and kind in the answer is checked against its list; what is not on the list is dropped and counted.
"""

import json
import logging

from library import app_settings
from library.ai import ai_ask
from library.country_gazetteer import count_country_mentions, detect_countries, slug_to_name
from library.db.models import Document, DocumentEvent
from library.entity_description_batch import supports_structured_output
from library.geo_event_kind_store import list_kinds
from library.geopolitics_service import ROLES, GeopoliticsError, normalize_text
from library.llm_usage.report import usage_report

logger = logging.getLogger(__name__)

TASK = "world_event_participants"  # model allowlist of library/llm_model_registry.py
SETTING_KEY = "world_event_participants_model"  # household default in app_settings
BUILTIN_DEFAULT_MODEL = "openrouter/mistralai/mistral-small-3.2-24b-instruct"
OPERATION = "world_event_participants"
MAX_TOKENS = 500
MAX_CONTEXT_CHARS = 1200
MAX_DOCUMENT_CANDIDATES = 8
MAX_TITLE_CHARS = 160

ROLE_HINTS = {
    "actor": "wykonawca, sprawca, inicjator",
    "target": "cel, adresat działania",
    "affected": "dotknięty skutkami",
    "location": "miejsce zdarzenia",
    "host": "gospodarz",
    "organizer": "organizator",
    "winner": "zwycięzca",
    "subject": "temat, podmiot zdarzenia",
}

RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "world_event_participants",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["title", "kind", "participants", "no_entities"],
            "properties": {
                "title": {"type": "string"},
                "kind": {"type": "string"},
                "no_entities": {"type": "boolean"},
                "participants": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["country", "role"],
                        "properties": {"country": {"type": "string"}, "role": {"type": "string"}},
                    },
                },
            },
        },
    },
}


def default_model(session) -> str | None:
    """The saved household choice while it is still allowed, else the built-in cheap model, else the first available."""
    from library.default_models import DEFAULT_LLM_MODEL
    from library.llm_model_registry import is_selectable, selectable_models

    saved = app_settings.get_setting(session, SETTING_KEY)
    if isinstance(saved, str) and is_selectable(saved, TASK):
        return saved
    for candidate in (BUILTIN_DEFAULT_MODEL, DEFAULT_LLM_MODEL):
        if is_selectable(candidate, TASK):
            return candidate
    ids = [item["id"] for item in selectable_models(TASK) if item["available"]]
    return ids[0] if ids else None


def _tag_slugs(tags) -> list[str]:
    if isinstance(tags, str):
        tags = tags.split(",")
    return [tag.strip()[5:] for tag in (tags or []) if isinstance(tag, str) and tag.strip().startswith("kraj-")]


def candidate_countries(session, row: DocumentEvent, doc) -> list[dict]:
    """Countries the model may name: those in the entry, the document's ``kraj-*`` tags, its most mentioned ones."""
    from library.entity_text import document_ner_text

    entry_text = " ".join(filter(None, (row.anchor_quote, row.description, row.date_text)))
    found: dict[str, str] = {c.slug: c.name_pl for c in detect_countries(entry_text)}
    if doc is not None:
        for slug in _tag_slugs(getattr(doc, "tags", None)):
            name = slug_to_name(slug)
            if name:
                found.setdefault(slug, name)
        for entry, _count in count_country_mentions(document_ner_text(doc))[:MAX_DOCUMENT_CANDIDATES]:
            found.setdefault(entry.slug, entry.name_pl)
    return [{"slug": slug, "name": name} for slug, name in found.items()]


def _context(row: DocumentEvent, doc) -> str:
    """The sentences around the quote; the quote alone when it cannot be located."""
    quote = normalize_text(row.anchor_quote or "")
    text = (getattr(doc, "text", None) or "") if doc is not None else ""
    at = text.find(quote) if quote else -1
    if at < 0:
        return quote[:MAX_CONTEXT_CHARS]
    half = max((MAX_CONTEXT_CHARS - len(quote)) // 2, 0)
    return normalize_text(text[max(at - half, 0): at + len(quote) + half])


def build_prompt(row: DocumentEvent, doc, countries: list[dict], kinds) -> str:
    roles = "\n".join(f"- {code}: {ROLE_HINTS.get(code, code)}" for code in ROLES)
    kind_lines = "\n".join(f"- {kind.code}: {kind.label}" for kind in kinds)
    country_lines = "\n".join(f"- {c['slug']}: {c['name']}" for c in countries) or "(brak kandydatów)"
    return (
        "Wypełniasz formularz rejestru wydarzeń na podstawie jednego wpisu z dokumentu. "
        "Odpowiedz wyłącznie obiektem JSON.\n\n"
        f"Opis wpisu: {normalize_text(row.description or '')}\n"
        f"Cytat: {normalize_text(row.anchor_quote or '')}\n"
        f"Kontekst: {_context(row, doc)}\n\n"
        f"Kraje do wyboru (slug: nazwa):\n{country_lines}\n\nRole:\n{roles}\n\nRodzaje wydarzenia:\n{kind_lines}\n\n"
        "Zasady:\n"
        "- \"title\": krótka nazwa wydarzenia po polsku (do 120 znaków), nie zdanie z opisu.\n"
        "- \"kind\": kod z listy rodzajów; gdy żaden nie pasuje, użyj \"other\".\n"
        "- \"participants\": tylko kraje z listy, których to wydarzenie naprawdę dotyczy; "
        "każdy z jedną rolą z listy. Miasto lub region wskazuje kraj jako \"location\".\n"
        "- Nie dodawaj kraju tylko dlatego, że występuje w dokumencie.\n"
        "- \"no_entities\": true tylko wtedy, gdy wydarzenie nie dotyczy żadnego kraju (awaria, premiera produktu); "
        "wtedy \"participants\" jest puste."
    )


def _parse(raw):
    if not isinstance(raw, str):
        return None
    decoder = json.JSONDecoder()
    for pos, char in enumerate(raw):
        if char == "{":
            try:
                result, _ = decoder.raw_decode(raw[pos:])
            except ValueError:
                continue
            if isinstance(result, dict):
                return result
    return None


def validate(data, countries: list[dict], kinds) -> tuple[dict | None, dict[str, int]]:
    """The checked proposal and the count of dropped items by reason; ``None`` when the answer is unusable."""
    rejected = {"invalid_json": 0, "unknown_country": 0, "unknown_role": 0, "duplicate": 0, "unknown_kind": 0}
    if data is None:
        rejected["invalid_json"] = 1
        return None, rejected
    allowed = {c["slug"]: c["name"] for c in countries}
    participants, seen = [], set()
    for item in data.get("participants") if isinstance(data.get("participants"), list) else []:
        if not isinstance(item, dict):
            continue
        slug = item.get("country") if isinstance(item.get("country"), str) else ""
        if slug not in allowed:
            rejected["unknown_country"] += 1
            continue
        role = item.get("role")
        if role not in ROLES:
            rejected["unknown_role"] += 1
            continue
        if (slug, role) in seen:
            rejected["duplicate"] += 1
            continue
        seen.add((slug, role))
        participants.append({"type": "country", "ref": slug, "label": allowed[slug], "role": role})
    kind = data.get("kind")
    if kind not in {k.code for k in kinds}:
        rejected["unknown_kind"] += 1 if kind else 0
        kind = None
    title = normalize_text(data.get("title") or "")[:MAX_TITLE_CHARS] if isinstance(data.get("title"), str) else ""
    return {
        "title": title or None,
        "kind": kind,
        "participants": participants,
        "no_entities": bool(data.get("no_entities")) and not participants,
    }, rejected


def suggest_participants(session, document_event_id: int, *, model: str | None = None) -> dict:
    """One short model call; returns ``{proposal, rejected, candidates, model, usage}`` and stores nothing."""
    row = session.get(DocumentEvent, document_event_id)
    if row is None:
        raise GeopoliticsError("Timeline entry not found", 404)
    model = model or default_model(session)
    if not model:
        raise GeopoliticsError("No model available for this task", 503)
    doc = session.get(Document, row.document_id)
    countries = candidate_countries(session, row, doc)
    kinds = list_kinds(session)
    response = ai_ask(
        build_prompt(row, doc, countries, kinds),
        model=model,
        temperature=0.1,
        max_token_count=MAX_TOKENS,
        operation=OPERATION,
        document_id=row.document_id,
        response_format=RESPONSE_SCHEMA if supports_structured_output(model) else None,
    )
    proposal, rejected = validate(_parse(response.response_text), countries, kinds)
    return {
        "proposal": proposal,
        "rejected": {key: value for key, value in rejected.items() if value},
        "candidates": countries,
        "model": model,
        "usage": usage_report(getattr(response, "usage", None)).as_dict(),
    }
