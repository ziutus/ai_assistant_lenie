"""Per-mention senses of closed-list common words; never global bare aliases."""

import json
import logging
import re

from sqlalchemy import select

from library import fabryka_client
from library.prompt_templates import load_active_prompt, resolve_decision_prompt, resolve_document_analysis_prompt
from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.db.models import DocumentEntity, DocumentOrganization, EntityReviewDecision, Organization
from library.entity_sense_classifier import _probability, decision_models
from library.llm_parallel import map_llm_calls
from library.llm_usage.context import llm_usage_context
from library.org_bare_heads import _pattern, _snippet
from library.transcript_chapter_boundaries import parse_sections

TASK = "ner_org_ambiguous_word_verification"
DECISION_TASK = "ner_org_ambiguous_word_decision"
logger = logging.getLogger(__name__)
TARGET = "Platforma Obywatelska"
FORMS = ("Platforma", "Platformy", "Platformie", "Platformę", "Platformą")
MAX_MENTIONS = 48
PUBLIC_DOCUMENT_TYPES = {"youtube", "webpage", "link", "movie"}
_ANSWERS = ["zwykly_rzeczownik", "partia_platforma_obywatelska", "inna_nazwana_organizacja"]


def is_bare(name):
    return name.strip().casefold() in {form.casefold() for form in FORMS}


def drop_bare_groups(groups):
    for key, group in list(groups.items()):
        if key[0] == "orgName" and all(is_bare(name) for name in [key[1], *group.get("variants", [])]):
            del groups[key]


def find_mentions(rows, text):
    names = [name for row in rows if row.entity_type == "orgName"
             for name in [row.entity_text, *(row.variants or [])] if len(name.split()) > 1]
    mentions = []
    for section in parse_sections(text):
        body = section.body
        spans = [m.span() for m in _pattern(names).finditer(body)] if names else []
        for match in re.finditer(r"\b(?:" + "|".join(FORMS) + r")\b", body):
            start, end = match.span()
            following = re.match(r"\s+(\w+)", body[end:])
            if (following and following[1][0].isupper()) or any(a <= start and end <= b for a, b in spans):
                continue
            mentions.append({"form": match[0], "quote": _snippet(body, start, end, 30),
                             "context": " ".join((body[max(0, start - 200):start] + "[[" + match[0]
                                                  + "]]" + body[end:end + 200]).split())})
            if len(mentions) == MAX_MENTIONS:
                return mentions
    return mentions


def _decision_models(config):
    return decision_models({**config, "ENTITY_SENSE_DECISION_MODELS":
                            config.get("NER_ORG_SENSE_DECISION_MODEL", "typesafe/jev-1.13")})


def _verify(mention, title, document_id, config, template, models, decision_template):
    from library.ai import ai_ask

    state = {"title": title, "context": mention["context"]}
    if models:
        try:
            with llm_usage_context(document_id=document_id):
                decision, options = resolve_decision_prompt(DECISION_TASK, state, models[0], decision_template)
                answer, raw = fabryka_client.choose_openrouter(
                    state, decision.system, options, model=models[0], prompt_version=decision.label,
                )
            if answer not in options:
                raise ValueError("Invalid organization sense")
            score = raw.get("confidence")
            if not _probability(score):
                probabilities = raw.get("probabilities")
                score = probabilities.get("po") if isinstance(probabilities, dict) else None
            return answer == "po" and _probability(score) and score >= 0.6, decision.label
        except (Exception, SystemExit):
            logger.warning("Organization decision failed; using context model", exc_info=True)
    prompt = resolve_document_analysis_prompt(TASK, template, payload=json.dumps(state, ensure_ascii=False))
    response = ai_ask(
        prompt.user, model=config.get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL,
        temperature=0.0, max_token_count=100, system_prompt=prompt.system,
        prompt_version=prompt.label, document_id=document_id,
        operation="ner_org_ambiguous_word_verification",
        response_format={"type": "json_schema", "json_schema": {
            "name": "ner_org_ambiguous_word_verification", "strict": True, "schema": {
                "type": "object", "properties": {"odpowiedz": {"type": "string", "enum": _ANSWERS}},
                "required": ["odpowiedz"], "additionalProperties": False,
            },
        }},
    )
    result = json.loads(response.response_text)
    if not isinstance(result, dict) or set(result) != {"odpowiedz"} or result["odpowiedz"] not in _ANSWERS:
        raise ValueError("Invalid organization word verdict")
    return result["odpowiedz"] == "partia_platforma_obywatelska", prompt.label


def target_rows(session, document_id, rows):
    if not rows:
        return []
    linked_ids = set(session.scalars(select(DocumentOrganization.document_entity_id).join(
        Organization, Organization.id == DocumentOrganization.organization_id,
    ).where(DocumentOrganization.document_id == document_id,
            Organization.canonical_name == TARGET)).all())
    return [row for row in rows if row.entity_type == "orgName"
            and (row.entity_text.casefold() == TARGET.casefold() or row.id in linked_ids)]


def blocked(session, doc, document_id, exclusions):
    from library.entity_service import is_excluded

    if is_excluded(exclusions, "orgName", TARGET, getattr(doc, "byline", None),
                   raw_terms=list(FORMS), document_id=document_id):
        return True
    decisions = session.scalars(select(EntityReviewDecision).where(
        EntityReviewDecision.document_id == document_id, EntityReviewDecision.entity_type == "orgName",
        EntityReviewDecision.decision.in_(("deleted", "rejected")),
    )).all()
    return any(d.entity_text.casefold() == TARGET.casefold() for d in decisions)


def refresh_mentions(session, document_id, rows, text, doc, exclusions):
    """Return True for success, disabled types or reviewer blocks; False on provider failure."""
    document_type = getattr(doc, "document_type", None)
    # Private, unknown and future types must reach neither provider, even as a fallback.
    if (getattr(document_type, "name", document_type) not in PUBLIC_DOCUMENT_TYPES
            or blocked(session, doc, document_id, exclusions)):
        for row in target_rows(session, document_id, rows):
            row.scoped_mentions = [m for m in (row.scoped_mentions or []) if not is_bare(m["form"])] or None
        return True
    targets = target_rows(session, document_id, rows)
    mentions = find_mentions(rows, text)
    try:
        config = load_config() if mentions else {}
        template = load_active_prompt(TASK, TASK) if mentions else None
        models = _decision_models(config) if mentions else []
        decision_template = load_active_prompt(DECISION_TASK, DECISION_TASK) if models else None
        results = map_llm_calls(lambda mention: _verify(
            mention, getattr(doc, "title", "") or "", document_id, config, template, models, decision_template,
        ), mentions)
    except (Exception, SystemExit):
        logger.warning("Ambiguous organization refresh failed for %s; retaining evidence", document_id, exc_info=True)
        return False
    accepted = [{"form": m["form"], "quote": m["quote"],
                 **({"prompt_version": version} if version else {})}
                for m, (confirmed, version) in zip(mentions, results, strict=True) if confirmed]
    if not targets and accepted:
        from library.organization_registry import resolve_or_create

        organization, confidence = resolve_or_create(session, TARGET, [])
        row = DocumentEntity(document_id=document_id, entity_type="orgName", entity_text=organization.canonical_name,
                             mention_count=0, variants=[], source="ner")
        session.add(row)
        session.flush()
        link = session.scalar(select(DocumentOrganization).where(
            DocumentOrganization.document_id == document_id, DocumentOrganization.organization_id == organization.id,
        ))
        if link is None:
            session.add(DocumentOrganization(document_id=document_id, organization_id=organization.id,
                                             document_entity_id=row.id, confidence=confidence))
        else:
            link.document_entity_id = row.id
        rows.append(row)
        targets = [row]
    for row in targets:
        other = [m for m in (row.scoped_mentions or []) if not is_bare(m["form"])]
        row.scoped_mentions = other + accepted or None
    return True
