"""Rule-based relation proposals from hostile actions named in a document (ADR-033), without a model.

"rosyjskich ataków … na Ukrainę" becomes an undated event with both countries and a PROPOSED assessment
actor → target on the security axis. There is one such event per (action, actor, target), so another
document naming it adds a source instead of a second proposal, and a rejected proposal stays rejected.
Negated and hypothetical sentences, mentions without a named target and statements about another year
are only reported.
"""

import logging

from sqlalchemy import select

from library.country_gazetteer import country_tag_for
from library.db.models import CountryRelationEvidence
from library.geopolitics_service import GeopoliticsError, create_event, propose_assessment
from library.hostile_action_mentions import HYPOTHETICAL, LOW_PRIORITY, NEGATED, HostileAction, detect_hostile_actions

logger = logging.getLogger(__name__)

AXIS = "security"
SCORE = -1  # "rywalizacja: wrogie manewry" — a sentence alone never justifies -2
CONFIDENCE = 0.5


def _slug(country: str) -> str:
    return country_tag_for(country).removeprefix("kraj-")


def _rationale(found: HostileAction, actor: str, target: str, reference) -> str:
    text = f"Tekst wymienia działanie „{found.phrase}”: {actor} → {target}."
    if found.status == LOW_PRIORITY:
        text += " Według tekstu nie jest to cel priorytetowy (co nie znaczy, że nie jest celem)."
    return f"{text} Data początku to data dokumentu ({reference.isoformat()}), nie data pierwszego ataku."


def _propose_pair(session, doc_id, found, actor, target, *, reference, user_id, summary) -> str:
    event, created = create_event(
        session,
        title=f"{found.label}: {actor} → {target}",
        participants=[(_slug(actor), "actor"), (_slug(target), "target")],
        source={"document_id": doc_id, "quote": found.sentence},
        detection_method="rule",
        user_id=user_id,
    )
    summary["event_ids"].append(event.id)
    summary["events_created" if created else "events_existing"] += 1
    if event.status == "rejected":
        return "rejected_before"
    if session.scalar(select(CountryRelationEvidence.event_id).where(CountryRelationEvidence.event_id == event.id)
                      .limit(1)) is not None:
        return "known"
    if reference is None:
        return "no_reference_date"
    assessment, assessment_created = propose_assessment(
        session,
        from_country=_slug(actor),
        to_country=_slug(target),
        axis=AXIS,
        score=SCORE,
        confidence=CONFIDENCE,
        valid_from=reference,
        rationale=_rationale(found, actor, target, reference),
        event_ids=[event.id],
        detection_method="rule",
        user_id=user_id,
    )
    summary["assessments_proposed" if assessment_created else "assessments_merged"] += 1
    if assessment.id not in summary["assessment_ids"]:
        summary["assessment_ids"].append(assessment.id)
    return "proposed" if assessment_created else "merged"


def propose_from_hostile_actions(session, doc_id: int, text: str, *, reference, user_id, summary) -> None:
    """Fill ``summary['hostile_actions']`` and store the proposals; nothing is committed here."""
    report = summary.setdefault("hostile_actions", [])
    for found in detect_hostile_actions(text):
        entry = {"label": found.label, "phrase": found.phrase, "actors": found.actors, "targets": found.targets,
                 "status": found.status, "quote": found.sentence, "outcomes": []}
        report.append(entry)
        if found.status in (NEGATED, HYPOTHETICAL):
            entry["outcomes"].append(found.status)
            continue
        if not found.targets:
            entry["outcomes"].append("no_target")
            continue
        if reference is not None and any(year != reference.year for year in found.years):
            entry["outcomes"].append("dated")
            continue
        for actor in found.actors:
            for target in found.targets:
                try:
                    with session.begin_nested():
                        outcome = _propose_pair(session, doc_id, found, actor, target,
                                                reference=reference, user_id=user_id, summary=summary)
                except GeopoliticsError as exc:
                    logger.info("geopolitics: hostile action rejected: %s", exc.message)
                    outcome = "invalid"
                entry["outcomes"].append(outcome)
