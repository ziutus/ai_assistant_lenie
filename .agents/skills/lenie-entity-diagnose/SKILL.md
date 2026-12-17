---
name: 'lenie-entity-diagnose'
description: 'Diagnose why a NER place/person/organization entity in a document was not recognized, geocoded, or linked correctly'
---

Read the complete workflow at `docs/agent/entity-diagnose-workflow.md` and follow it exactly.
For NAS API `GET` requests that fail to connect from the Windows Codex sandbox, follow the retry rule under “Dostęp do NAS i wdrożenia” in `AGENTS.md`.

Ask for the `document_id` and either the exact entity text or the chapter/fragment where the user noticed the problem, if not already given. Inspect the entity's `document_entities` row, its source-text context in `document_chunks`, and the type-specific resolution mechanism (geocoding for places, the person registry for persName, the organization registry for orgName) before proposing a fix. Check whether this is a live code bug or stale data sitting under a mechanism that was already fixed after the record was created (workflow Stage 2b). Do not implement a fix without a concrete example from the actual document and a regression test based on it.

Before touching any code, deploying to NAS, or mutating production data (PATCH/POST/SQL on `192.168.200.7`): explain to the user why the bug occurred and what fix you propose (code change vs. data-only fix vs. both), then wait for explicit approval (workflow Stage 3). Reads/diagnosis (SELECT, GET) don't need approval; changes do.

Prefer fixes that survive a fresh NER run and prevent the same failure in other documents where the evidence supports it. For each proposal, name the mechanism that makes it durable (for example, a replayed review decision, a scoped rule, a gazetteer entry, or a pipeline change), say what will happen when NER is rerun, and state which documents it covers (this document, the channel, or all documents with matching evidence). For ambiguous names, require context before applying a rule across documents. Treat a one-off edit or rerun as repair of existing data and explain whether the underlying failure can recur. After approval, verify that a fresh NER run preserves the intended result. For a reusable fix, include a regression example that should match and, where ambiguity is possible, an example that should stay unchanged.

Once approved, implement the fix (workflow Stage 4). In Codex, implement it yourself, with a regression test, and review your own diff against the approved scope. In Claude Code, delegate to Codex (`Agent` with `subagent_type: "codex:codex-rescue"`) and evaluate its diff and test; if delegation is unavailable, implement it yourself and say so. After deploy and verification, update the relevant documentation (workflow Stage 6) so a future diagnosis of the same mechanism finds it already covered, then append one entry to the case log (workflow Stage 7, `docs/ner-entity-diagnose-case-log.md`) using its template.

For a confirmed contextual place-classification error, prepare a labelled JSON evaluation case from the audited request and response. Add it as part of the approved work, following the Stage 7 instructions for the place-context evaluation fixture.
