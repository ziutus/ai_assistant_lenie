# ADR-040: Bare surname shared by several persons of one document

**Date:** 2026-11-30
**Status:** Proposed — plan only, no implementation; deliberately deferred until similar cases recur
**Decision Makers:** Ziutus
**Extends:** [ADR-037](adr-037-person-registry-dedicated-tables.md) (person registry)

## Context

`library/person_registry.py` ties a bare surname to a person of the same document
only when exactly one linked person fits (`find_document_person()`,
`person_link_for_mention()`). With two or more candidates it deliberately does not
guess. A single-word mention then goes to Wikidata, and without a hit it is
skipped.

Case [E077](../ner-entity-diagnose-case-log.md), document #11299: the transcript
discusses Khalifa Haftar and his son Saddam Haftar. The rows "Haftar" and
"Haftara" stayed without a person, although every sentence reviewed made clear
that the bare surname meant the father. A broken registry row in the genitive
("Halify Haftara") added a third candidate. An alias "Haftar" on the right person
does not settle it, because the other persons still match by their last name.

PR #1098 fixed the inflection part (the "X+a" row folds into "X"). The choice
between persons was made by hand with `POST /document/<id>/persons/merge`. This
ADR records the possible automation of that choice ("B3").

## Proposed decision

1. **Only for the ambiguous case:** a single-word `persName` row for which two or
   more persons already linked to the document fit. Zero or one candidate keeps
   today's behaviour.
2. **A closed choice by a model** (`NER_CONTEXT_MODEL`, Bielik by default, JSON
   schema). Input: the sentences around the bare mentions, the document title and
   the candidates (canonical name, short description, full-name mentions in this
   document). Answer: one candidate id, `mixed` (the mentions refer to different
   persons) or `uncertain`.
3. **Fail open.** Only one candidate with high confidence changes anything;
   `mixed`, `uncertain`, an unusable answer or a provider error leave the row
   unlinked.
4. **The result folds the surname row into the chosen person's row** of that
   document only. No global alias is created, and `persons` and other documents
   are not touched.
5. **Human decisions win.** `source='manual'` rows and replayed
   `entity_review_decisions` are never overridden. The verdict is stored in
   `ner_context_classifications`.

## Open questions

- A fold is hard to undo: counts are summed. Is an explicit "which person" link on
  `document_entities` (reversible, visible as an automatic proposal) worth a
  migration?
- Should a high-confidence result apply by itself, or only appear as a proposal
  the reviewer accepts?
- One row holds all mentions of the surname. If `mixed` turns out to be common in
  family or dynasty topics, per-mention attribution is a separate, larger design.
- Is Bielik good enough here? It has to be measured on real cases first (a fixture
  like `tests/fixtures/person_context_cases.json`, including `mixed` ones).

## When to revisit

Implement when the same symptom is reported again in other documents, not on the
strength of one case. Before that, count how many documents have an unlinked
single-word person with two or more matching linked persons, after discounting
broken registry rows (those are a data fix).

## Alternatives considered

- **Keep the manual merge** (current state): no model risk, one action per
  document, replayed after entity refreshes.
- **Rule: the most mentioned, or the first fully named, person wins** — no model,
  but silently wrong for exactly the family cases this is about.
- **Trust a surname alias** — aliases are also added automatically by earlier
  resolutions, so they are not curated evidence.

## Related artifacts

- `backend/library/person_registry.py`, `backend/library/entity_overrides.py`
- [Entity diagnosis workflow](../agent/entity-diagnose-workflow.md), persons table
