"""Deterministic registry-name detection with bounded Polish inflection and reader vetoes."""

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from library import concept_service
from library.db.models import Concept, ConceptMentionLink, Document, DocumentEntity, EntityReviewDecision, NerExclusion
from library.geopolitics_service import name_key

_FIRST_LETTER = re.compile(r"[^\W\d_]")


def _word_pattern(word: str) -> str:
    if word.isupper():
        return re.escape(word)
    forms = {word}
    if len(word) >= 5 and word.isalpha():
        lower = word.casefold()
        if lower.endswith("ie"):
            forms.update(word[:-1] + ending for ending in ("a", "u", "em", "om", "ami", "ach"))
        elif lower.endswith(("y", "i", "e")):
            forms.update(word[:-1] + ending for ending in ("y", "i", "e", "ego", "emu", "ym", "im", "ych", "ich",
                                                          "ymi", "imi", "a", "ą", "ej"))
            if lower.endswith(("ki", "gi")):
                # Also a masculine plural noun ("ataki" → atak, ataku, ataków); on an adjective these
                # endings only add non-words.
                forms.update(word[:-1] + ending for ending in ("", "u", "iem", "owi", "ów", "om", "ami", "ach"))
        elif lower.endswith("a"):
            forms.update(word[:-1] + ending for ending in ("y", "i", "ę", "ą", "o", "om", "ami", "ach"))
            if lower.endswith(("ska", "cka", "dzka")):
                # After k, -iej gives forms such as królewskiej. The narrow suffix rule
                # also accepts the noun Polska, for which the extra Polskej is harmless.
                forms.update(word[:-1] + ending for ending in ("ej", "iej"))
            elif lower.endswith(("alna", "arna", "yjna", "iczna", "yczna")):
                forms.add(word[:-1] + "ej")
            if lower.endswith("ina"):
                # Limit -ie to -ina nouns such as rodzina → rodzinie.
                forms.add(word[:-1] + "ie")
        else:
            forms.update(word + ending for ending in ("a", "u", "em", "iem", "i", "y", "ów", "ami", "ach",
                                                     "om", "owi", "ie"))
            # Latin neuter nouns take their plural from the stem: interregnum → interregna, kryteriów.
            # The longer endings leave out Polish words such as "rozum".
            if lower.endswith(("ium", "uum", "num", "dum", "tum", "rum")):
                forms.update(word[:-2] + ending for ending in ("a", "ów", "om", "ami", "ach"))
    return "(?i:" + "|".join(re.escape(form) for form in sorted(forms, key=lambda value: (-len(value), value))) + ")"


def _name_pattern(name: str) -> re.Pattern:
    parts = re.split(r"([^\W\d_]+)", name, flags=re.UNICODE)
    pattern = "".join(_word_pattern(part) if index % 2 else
                      "".join(r"\s+" if bit.isspace() else re.escape(bit) for bit in re.split(r"(\s+)", part))
                      for index, part in enumerate(parts))
    return re.compile(r"(?<!\w)" + pattern + r"(?!\w)")


@dataclass
class ConceptMatch:
    concept: Concept
    surfaces: list[str]
    mention_count: int
    skip_reason: str | None = None


def registry_name_spans(text: str, entries, *, case_sensitive_initial=False):
    """Find non-overlapping registry spans, preferring the longest match."""
    candidates = []
    for entry in entries:
        for name in sorted({entry.name, *(alias.alias for alias in entry.aliases)}):
            if not name.strip():
                continue
            initial = _FIRST_LETTER.search(name) if case_sensitive_initial else None
            for match in _name_pattern(name).finditer(text):
                if initial and _FIRST_LETTER.search(match.group())[0] != initial[0]:
                    continue
                candidates.append((match.start(), match.end(), entry, match.group()))
    accepted = []
    for candidate in sorted(candidates, key=lambda item: (item[0] - item[1], item[0], item[2].id)):
        start, end = candidate[:2]
        if not any(start < other[1] and other[0] < end for other in accepted):
            accepted.append(candidate)
    return sorted(accepted, key=lambda item: item[0])


def find_concept_mentions(text: str, concepts) -> list[ConceptMatch]:
    """Pure matcher; registry id breaks ties."""
    found = {}
    for _start, _end, concept, surface in registry_name_spans(text, concepts):
        match = found.setdefault(concept.id, ConceptMatch(concept, [], 0))
        match.mention_count += 1
        if surface not in match.surfaces:
            match.surfaces.append(surface)
    return list(found.values())


def plan_concept_mentions(session, document_id: int, text: str) -> list[ConceptMatch]:
    """Read-only plan shared by refresh and the backfill, including reasons for every veto."""
    from library.entity_service import is_excluded

    concepts = session.scalars(select(Concept).options(selectinload(Concept.aliases))).all()
    matches = find_concept_mentions(text, concepts)
    if not matches:
        return []
    rows = session.scalars(select(DocumentEntity).where(
        DocumentEntity.document_id == document_id, DocumentEntity.entity_type == "conceptName",
    )).all()
    links = session.scalars(select(ConceptMentionLink).where(ConceptMentionLink.document_id == document_id)).all()
    decisions = session.scalars(select(EntityReviewDecision).where(
        EntityReviewDecision.document_id == document_id, EntityReviewDecision.entity_type == "conceptName",
    ).order_by(EntityReviewDecision.created_at.desc(), EntityReviewDecision.id.desc())).all()
    exclusions = session.scalars(select(NerExclusion)).all()
    doc = session.get(Document, document_id)
    for match in matches:
        concept = match.concept
        names = [concept.name, *(alias.alias for alias in concept.aliases), *match.surfaces]
        keys = {name_key(value) for value in names}
        confirmed = {link.name_key for link in links if link.concept_id == concept.id and link.status == "confirmed"}
        if any({name_key(row.entity_text), *(name_key(value) for value in (row.variants or []))} & (keys | confirmed)
               for row in rows):
            match.skip_reason = "existing concept row"
            continue
        latest = next((decision for decision in decisions if name_key(decision.entity_text) in keys), None)
        if latest and (latest.decision in {"deleted", "rejected", "product_to_entity", "renamed"}
                       or latest.decision.startswith("excluded_")):
            match.skip_reason = "reader decision: " + latest.decision
        elif any(link.concept_id == concept.id and link.name_key in keys and link.status == "rejected" for link in links):
            match.skip_reason = "rejected concept link"
        elif is_excluded(exclusions, "conceptName", concept.name, getattr(doc, "byline", None),
                         raw_terms=names, document_id=document_id):
            match.skip_reason = "NER exclusion"
    return matches


def concept_surfaces(concept: Concept, text: str) -> tuple[list[str], int]:
    """Every spelling of one concept (names and expansions, inflected) found in ``text``, and their number."""
    match = next(iter(find_concept_mentions(text, [concept])), None)
    return (match.surfaces, match.mention_count) if match else ([], 0)


def apply_concept_mentions(session, document_id: int, text: str) -> list[DocumentEntity]:
    """Add canonical NER rows and confirmed links, without committing the caller's transaction."""
    rows = []
    for match in plan_concept_mentions(session, document_id, text):
        if match.skip_reason:
            continue
        concept = match.concept
        row = DocumentEntity(
            document_id=document_id, entity_type="conceptName", entity_text=concept.name, source="ner",
            mention_count=match.mention_count,
            variants=[surface for surface in match.surfaces if surface.casefold() != concept.name.casefold()],
        )
        session.add(row)
        session.flush()
        concept_service.link_mentions(session, concept.name, concept.id, document_ids=[document_id])
        rows.append(row)
    return rows
