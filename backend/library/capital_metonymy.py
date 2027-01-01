"""Capital names judged per mention: the city itself, or the government that sits there.

"W tle rozmów Moskwy z Waszyngtonem" names two governments, "rozmowy w Moskwie" names a city, and one
document may say both (doc #11334). NER and the group-level place classifier give one type per name, so
every mention of a closed list of capitals is decided separately: unambiguous syntax by rules, the rest by
a small one-sentence question to Bielik (NER_CONTEXT_MODEL, so a locally served model can take over).

Only one sense in the document: one ordinary entity of that type. Both senses: a place row and an
organization row that carry only their own quoted ``scoped_mentions`` (``exclusive``), so the bare name
never counts a mention of the other sense.
"""

from __future__ import annotations

import json
import logging
import re
from functools import cache, partial

from sqlalchemy import select

from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.db.models import DocumentEntity, DocumentOrganization, EntityReviewDecision
from library.llm_parallel import map_llm_calls
from library.org_bare_heads import _pattern, _snippet
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.transcript_chapter_boundaries import parse_sections

logger = logging.getLogger(__name__)

TASK = "ner_capital_metonymy"

PLACE = "miejsce"
GOVERNMENT = "wladze"
MAX_MENTIONS = 100
PLACE_TYPES = ("placeName", "geogName")

# name -> (nominative, genitive, dative, accusative, instrumental, locative)
_DECLENSIONS = {
    "Moskwa": ("Moskwa", "Moskwy", "Moskwie", "Moskwę", "Moskwą", "Moskwie"),
    "Waszyngton": ("Waszyngton", "Waszyngtonu", "Waszyngtonowi", "Waszyngton", "Waszyngtonem", "Waszyngtonie"),
    "Kijów": ("Kijów", "Kijowa", "Kijowowi", "Kijów", "Kijowem", "Kijowie"),
    "Pekin": ("Pekin", "Pekinu", "Pekinowi", "Pekin", "Pekinem", "Pekinie"),
    "Teheran": ("Teheran", "Teheranu", "Teheranowi", "Teheran", "Teheranem", "Teheranie"),
    "Bruksela": ("Bruksela", "Brukseli", "Brukseli", "Brukselę", "Brukselą", "Brukseli"),
    "Berlin": ("Berlin", "Berlina", "Berlinowi", "Berlin", "Berlinem", "Berlinie"),
    "Paryż": ("Paryż", "Paryża", "Paryżowi", "Paryż", "Paryżem", "Paryżu"),
    "Londyn": ("Londyn", "Londynu", "Londynowi", "Londyn", "Londynem", "Londynie"),
    "Warszawa": ("Warszawa", "Warszawy", "Warszawie", "Warszawę", "Warszawą", "Warszawie"),
    "Mińsk": ("Mińsk", "Mińska", "Mińskowi", "Mińsk", "Mińskiem", "Mińsku"),
    "Ankara": ("Ankara", "Ankary", "Ankarze", "Ankarę", "Ankarą", "Ankarze"),
    "Rijad": ("Rijad", "Rijadu", "Rijadowi", "Rijad", "Rijadem", "Rijadzie"),
    "Damaszek": ("Damaszek", "Damaszku", "Damaszkowi", "Damaszek", "Damaszkiem", "Damaszku"),
    "Bagdad": ("Bagdad", "Bagdadu", "Bagdadowi", "Bagdad", "Bagdadem", "Bagdadzie"),
    "Kabul": ("Kabul", "Kabulu", "Kabulowi", "Kabul", "Kabulem", "Kabulu"),
    "Kair": ("Kair", "Kairu", "Kairowi", "Kair", "Kairem", "Kairze"),
    "Islamabad": ("Islamabad", "Islamabadu", "Islamabadowi", "Islamabad", "Islamabadem", "Islamabadzie"),
    "Seul": ("Seul", "Seulu", "Seulowi", "Seul", "Seulem", "Seulu"),
    "Pjongjang": ("Pjongjang", "Pjongjangu", "Pjongjangowi", "Pjongjang", "Pjongjangiem", "Pjongjangu"),
    "Tokio": ("Tokio",),
}
CAPITALS = {name: tuple(dict.fromkeys(forms)) for name, forms in _DECLENSIONS.items()}

_RELATION = (r"(?:rozm[oó]w|negocjacj|relacj|stosunk|napi[eę][ćc]|porozumie|sp[oó]r|sojusz|konflikt|"
             r"kontakt|dialog)\w*(?:\s+[a-ząćęłńóśźż]+[aąeyiu]ch)?")
# "władze Kijowa" are the city's own authorities, "przedmieścia Moskwy" the city itself.
_CITY_HEAD = re.compile(r"\b(?:władz\w*|mer\w*|mieszkańc\w*|przedmieś\w*|centr(?:um|a)|dzielnic\w*|okolic\w*|"
                        r"ulic\w*|lotnisk\w*)\s+$", re.IGNORECASE)
_SHIP = re.compile(r"\b(?:krążownik|okręt|lotniskow|niszczyciel|freg|korwet)\w*\s+$", re.IGNORECASE)

_SCHEMA = {"type": "json_schema", "json_schema": {
    "name": "ner_capital_metonymy", "strict": True, "schema": {
        "type": "object", "properties": {"odpowiedz": {"type": "string", "enum": [GOVERNMENT, PLACE]}},
        "required": ["odpowiedz"], "additionalProperties": False,
    },
}}


def is_exclusive(row) -> bool:
    return any(m.get("exclusive") for m in (row.scoped_mentions or []))


def rule_sense(name: str, before: str, form: str) -> str | None:
    """Sense that the syntax alone settles, or None. ``before`` is the text preceding the mention."""
    _, genitive, _, _, instrumental, locative = (_DECLENSIONS[name] * 6)[:6]
    tail = before[-120:]
    preposition = re.search(r"(?:^|\W)([A-Za-ząćęłńóśźż]+)\s+$", tail)
    preposition = preposition[1].casefold() if preposition else ""
    if len(CAPITALS[name]) > 1:
        if form == locative and preposition in ("w", "we"):
            return PLACE
        if form == instrumental and preposition in ("pod", "nad"):
            return PLACE
    if form == genitive and _CITY_HEAD.search(tail):
        return PLACE
    capitals = "|".join(re.escape(f) for forms in CAPITALS.values() for f in forms)
    # "rozmów Moskwy z Waszyngtonem", "negocjacje z Paryżem i Londynem", "napięć między Kijowem i Waszyngtonem"
    if form in (genitive, instrumental) and re.search(
        _RELATION + r"\s+(?:między\s+|pomiędzy\s+|ze?\s+)?(?:(?:" + capitals + r")\s+(?:z|ze|a|i)\s+)?$",
        tail, re.IGNORECASE,
    ):
        return GOVERNMENT
    return None


def find_mentions(text: str, name: str, other_names: list[str]) -> list[dict]:
    """Every mention of the capital, except those inside a longer entity name or naming a ship."""
    mentions = []
    head = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(f) for f in CAPITALS[name]) + r")(?![\w-])")
    longer = [n for n in other_names if len(n.split()) > 1 and head.search(n)]
    for section in parse_sections(text):
        body = section.body
        spans = [m.span() for m in _pattern(longer).finditer(body)] if longer else []
        for match in head.finditer(body):
            start, end = match.span()
            if _SHIP.search(body[:start]) or any(a <= start and end <= b for a, b in spans):
                continue
            left = re.split(r"[.!?…]\s+|\n", body[max(0, start - 250):start])[-1]
            right = re.split(r"[.!?…](?:\s|$)|\n", body[end:end + 200])[0]
            mentions.append({"form": match[0], "quote": _snippet(body, start, end, 30), "before": left,
                             "context": " ".join(f"{left}[[{match[0]}]]{right}".split())})
    return mentions


def _ask_model(mention: dict, model: str, document_id: int, template) -> tuple[str, str]:
    from library.ai import ai_ask

    prompt = resolve_document_analysis_prompt(
        TASK, template, context=mention["context"],
    )
    response = ai_ask(
        prompt.user, model=model, temperature=0.0, max_token_count=30, system_prompt=prompt.system, prompt_version=prompt.label,
        response_format=_SCHEMA, operation=TASK, document_id=document_id,
    )
    answer = response.response_text.strip()
    try:
        answer = json.loads(answer)["odpowiedz"]
    except (ValueError, KeyError, TypeError):
        pass  # A local server without JSON-schema support answers with the bare word.
    answer = str(answer).strip().strip('."').casefold().replace("władze", GOVERNMENT)
    if answer not in (PLACE, GOVERNMENT):
        raise ValueError(f"Invalid capital sense: {answer[:40]!r}")
    return answer, prompt.label


def classify_mentions(name: str, mentions: list[dict], document_id: int, get_template=None) -> list[str] | None:
    """One sense per mention, or None when any model answer is missing (the capital then stays as it was)."""
    senses = [rule_sense(name, m["before"], m["form"]) for m in mentions]
    open_indexes = [i for i, sense in enumerate(senses) if sense is None]
    try:
        if not open_indexes:
            return senses
        model = load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL
        template = get_template() if get_template is not None else load_active_prompt(TASK, TASK)
        answers = map_llm_calls(lambda i: _ask_model(mentions[i], model, document_id, template), open_indexes)
    except (Exception, SystemExit):  # config loading can exit
        logger.warning("Capital sense of %s failed for document %s", name, document_id, exc_info=True)
        return None
    for index, (answer, version) in zip(open_indexes, answers, strict=True):
        senses[index] = answer
        mentions[index]["prompt_version"] = version
    return senses


def _blocked(rows, name, decisions, exclusions, author, document_id) -> bool:
    """A human decision or an exclusion about this name wins over the classifier."""
    from library.entity_service import is_excluded

    forms = {f.casefold() for f in CAPITALS[name]}
    if any(row.source not in (None, "ner", "geocoded") for row in rows):
        return True
    if any((d.entity_text or "").casefold() in forms for d in decisions):
        return True
    return any(is_excluded(exclusions, entity_type, name, author, raw_terms=list(CAPITALS[name]),
                           document_id=document_id) for entity_type in ("orgName", "placeName"))


def _assign(row: DocumentEntity, name: str, mentions: list[dict], mixed: bool) -> None:
    evidence = [item for item in (row.prompt_evidence or [])
                if not item["prompt_version"].startswith(f"{TASK}-")]
    evidence.extend({"form": m["form"], "quote": m["quote"], "prompt_version": m["prompt_version"]}
                    for m in mentions if "prompt_version" in m and not mixed)
    row.prompt_evidence = evidence or None
    if mixed:
        row.mention_count = 0
        row.variants = []
        row.scoped_mentions = [
            {"form": m["form"], "quote": m["quote"], "exclusive": True,
             **({"prompt_version": m["prompt_version"]} if "prompt_version" in m else {})}
            for m in mentions
        ]
    else:
        row.mention_count = len(mentions)
        row.variants = list(dict.fromkeys(m["form"] for m in mentions if m["form"] != name))
        row.scoped_mentions = None


def apply_capital_metonymy(session, document_id: int, rows: list, text: str, doc, exclusions: list) -> list:
    """Split the capitals of ``rows`` by the sense of each mention; returns the resulting rows."""
    from library.organization_registry import resolve_or_create

    rows = list(rows)
    decisions = session.scalars(select(EntityReviewDecision).where(
        EntityReviewDecision.document_id == document_id,
    )).all()
    links = session.scalars(select(DocumentOrganization).where(
        DocumentOrganization.document_id == document_id,
    )).all()
    other_names = [n for row in rows for n in (row.entity_text, *(row.variants or []))]
    author = getattr(doc, "byline", None)

    get_template = cache(partial(load_active_prompt, TASK, TASK))
    for name, forms in CAPITALS.items():
        folded = {f.casefold() for f in forms}
        # spaCy may name a place group after a broken lemma ("Kijowem" -> "Kijoew"); its surface forms
        # still say which capital it is. The correctly named row comes first, so it is the one kept.
        own = sorted(
            (row for row in rows if row.entity_type in (*PLACE_TYPES, "orgName")
             and (row.entity_text.casefold() in folded
                  or (row.entity_type in PLACE_TYPES and row.variants
                      and all(value.casefold() in folded for value in row.variants)))),
            key=lambda row: row.entity_text.casefold() not in folded,
        )
        if not own or _blocked(own, name, decisions, exclusions, author, document_id):
            continue
        own_ids = {row.id for row in own}
        if any(link.document_entity_id in own_ids and link.review_status == "approved" for link in links):
            continue
        mentions = find_mentions(text, name, other_names)
        if not mentions or len(mentions) > MAX_MENTIONS:
            continue
        senses = classify_mentions(name, mentions, document_id, get_template)
        if senses is None:
            continue
        by_sense = {sense: [m for m, s in zip(mentions, senses, strict=True) if s == sense]
                    for sense in (PLACE, GOVERNMENT)}
        mixed = all(by_sense.values())

        for sense, types in ((PLACE, PLACE_TYPES), (GOVERNMENT, ("orgName",))):
            matching = [row for row in own if row.entity_type in types]
            keep = matching[0] if by_sense[sense] and matching else None
            for row in matching:
                if row is keep:
                    continue
                for link in [link for link in links if link.document_entity_id == row.id]:
                    session.delete(link)
                    links.remove(link)
                session.flush()  # the link goes before the row it points at
                session.delete(row)
                rows.remove(row)
            if not by_sense[sense]:
                continue
            if keep is None:
                organization = confidence = None
                entity_text = name
                if sense == GOVERNMENT:
                    organization, confidence = resolve_or_create(session, name, list(forms))
                    entity_text = organization.canonical_name
                session.flush()  # free the unique (document, type, text) key of the deleted rows
                keep = DocumentEntity(document_id=document_id, entity_type=types[0], entity_text=entity_text,
                                      mention_count=0, variants=[], source="ner")
                session.add(keep)
                session.flush()
                rows.append(keep)
                if organization is not None:
                    link = next((link for link in links if link.organization_id == organization.id), None)
                    if link is None:
                        link = DocumentOrganization(document_id=document_id, organization_id=organization.id,
                                                    document_entity_id=keep.id, confidence=confidence)
                        session.add(link)
                        links.append(link)
                    else:
                        link.document_entity_id = keep.id
            if keep.entity_text.casefold() not in folded:
                keep.entity_text = name
                keep.geocode = None
                keep.geocode_id = None
            _assign(keep, name, by_sense[sense], mixed)
        session.flush()
    return rows
