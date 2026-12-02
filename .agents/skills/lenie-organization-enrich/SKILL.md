---
name: 'lenie-organization-enrich'
description: 'Check and complete one organization of the Lenie registry: duplicates under another translation or abbreviation, canonical name, aliases, description, type, countries and links, with sources; applied only after approval. `--missing` lists organizations with gaps'
---

Complete ONE organization of the global registry in a single pass, so nothing has to be asked
for separately: duplicates, name, aliases, description, type, **countries**, links and (for
companies) registry numbers. Everything is proposed first and written through the existing REST
endpoints only after the user approves.

Work and talk with the user in Polish. Repository paths are relative to the repository root.

## Input

One of:

- an organization id or a link `http://192.168.200.7:3000/organizations/<id>`,
- a name ("Tarcza Narodu"),
- a document link `/ner/<doc>/<chapter>` or `/read/<doc>` plus a name,
- `--missing [N]`: only list organizations with gaps (see the last section).

## Runtime and API configuration

Base URL `http://192.168.200.7:5055`, header `x-api-key: $LENIE_API_KEY` (`user` or `service`
key). Never print the key or write it to the repository. If it is missing, expired (HTTP 401)
or read-only, do NOT create a key: ask the user to run, on the dev machine with the NAS database
settings (`backend/imports/CLAUDE.md`, "Running scripts against the NAS production DB"):

```
python imports/api_key_admin.py create --kind service --name <agent>-organization-enrich-<yyyy-mm-dd> --ttl 2h
```

In PowerShell send JSON as UTF-8 bytes and decode responses as UTF-8 (Polish names break
otherwise). Check every HTTP status; after an uncertain write, re-read before retrying.

## Step 1: Find the record and read what exists

- `GET /organizations?q=<name>&limit=100` (matches canonical names and aliases),
- `GET /organizations/<id>`: name, type, description, aliases, website, `wikipedia_url`,
  `links`, headquarters, `obsidian_note_path`, `note`, `ambiguous_with`,
- `GET /organizations/<id>/countries` (`countries` and `suggestions`),
- `GET /organizations/<id>/documents` and `GET /organizations/<id>/identifiers`.

Read the sentences that mention it in the documents (`GET /website_get?id=<doc>`,
`GET /document/<doc>/chapter_sections?with_sentences=1`). They decide **which** organization is
meant; quote at least one. An `organization_type` of `country` is a state entity: only report
it, do not merge or rename it.

## Step 2: Look for duplicates

The registry matches only exact names and aliases, so the same organization easily exists
twice. Search `GET /organizations?q=` with a distinctive word stem for each of:

- every plausible Polish translation (Arabic "watan" gave both "Tarcza Ojczyzny" and
  "Tarcza Narodu"),
- transliterations of the original name, the English name, the abbreviation and its expansion,
- shortened and inflected forms, former names.

Judge candidates by description and documents, not by similar names ("Africa Corps" and
"Afrika Korps" are different). For each real duplicate run
`GET /organizations/<source>/merge_preview?target_id=<target>` and show what moves and what is
**lost** (`source_fields_dropped`, the source's description). Recommend which name survives and
say why (the user's Obsidian notes' wording counts).

## Step 3: Verify facts in external sources

Use web search; prefer the organization's own site, Wikipedia (pl, en, original language) and
established media or research centres. Send only the organization's name and public context in
queries, never document text from private documents or anything about the user. For an
organization from a private document, ask before searching.

Every statement of the new description needs a source from this run. Do not write facts from
model memory. When sources disagree, leave the claim out or mark the disagreement. Dates beat
"recently"; skip volatile numbers (strength, headcount).

## Step 4: Prepare the full profile

Go through **every** row; write "bez zmian" or "nie dotyczy" instead of silently skipping one.

| Field | Rule |
|---|---|
| Canonical name | Polish name in the nominative; established or most literal translation |
| Aliases | inflected Polish forms, the other translations, original/transliterated and English names, unambiguous abbreviations. Both apostrophe variants (`'` and `’`) when a name has one |
| Description | 2-5 sentences in Polish: what it is, where, who leads or backs it, since when, original name |
| Type | reuse an existing value (`GET /organizations` shows them) before inventing one |
| Countries | `based_in` (siedziba w), `operates_in` (działa w), `linked_to` (powiązana z), each with a reason |
| Website, Wikipedia, links | only addresses you opened or saw in search results |
| Headquarters address | only when published; it is geocoded |
| Obsidian note | only an existing note path (`obsidian_note_path`); this skill writes no notes |
| Registry numbers | companies only; for a Polish NIP/KRS use `GET /company_registry/check` (read-only) |

Aliases are **global**: every later document resolves them to this organization. Never add a
common word ("koalicja", "platforma"), a bare head of a longer name, or a name or abbreviation
shared by several organizations ("Kongres", "SAF"); report those as ambiguous instead.

Countries: `suggestions` are only the `kraj-*` tags of the documents the organization appears
in. A news review suggests a dozen unrelated countries and may miss the important one, so decide
from the sources. Do not add every country that is merely mentioned. The slug is the `kraj-<slug>`
one (`jemen`, `arabia-saudyjska`); an unknown slug answers 400.

## Step 5: Present the proposal and WAIT

One message: merges (with preview effects), name, aliases, the full new description (and the
old one), type, a countries table, links and identifiers, the source links, and anything left
unsure. State the global side effects (merge cannot be undone from the UI; a rename changes
every linked document entity). Nothing is written before the user answers; a partial answer
approves only what it names.

## Step 6: Apply, in this order

1. Merge: `POST /organizations/<source>/merge` `{"target_organization_id": T, "make_global_alias": true}`.
2. Fields: `PATCH /organizations/<id>` with only the changed keys among `canonical_name`,
   `description`, `organization_type` (a code of the `organization_types` dictionary, read it with
   `GET /organization_types`; free text is a 400; propose a new type to the user and add it with
   `POST /organization_types` only after approval), `website`, `wikipedia_url`, `links`
   (`[{url, label}]`, replaces the whole list: keep the existing entries),
   `headquarters_address`, `obsidian_note_path`.
3. Aliases: `POST /organizations/<id>/aliases` `{"alias": "...", "alias_kind": "inflection"|"abbreviation"|"former_name"|"manual"}`.
4. Countries: `POST /organizations/<id>/countries` `{"country_slug": "jemen", "relation": "based_in", "note": "..."}`.
5. Identifiers: `POST /organizations/<id>/identifiers` `{"country_code", "identifier_type", "value", "source_url"}`.

A 409 means another organization owns that name, alias or number: stop that item, report it and
treat it as a possible duplicate (back to Step 2). Never test a write on a real id "to see the
error"; use only approved actions.

## Step 7: Verify and report

Re-read the organization, its countries, identifiers and documents. Report in Polish what
changed, what was left on purpose and what stays unverified, with the link
`http://192.168.200.7:3000/organizations/<id>` and the sources used. Say that the page was not
opened in a browser unless it was.

## `--missing [N]`: list gaps

Read-only; no REST endpoint lists countries for many organizations, so use SQL on the NAS
database (`docs/CICD/NAS_Deployment.md`, port 5434). Show the N (default 10) most-used ones and
let the user pick; enrich them one at a time, never in bulk without approval of each profile.

```sql
SELECT o.id, o.canonical_name,
       count(DISTINCT d.document_id) AS documents,
       coalesce(o.description, '') = '' AS no_description,
       coalesce(o.organization_type, '') = '' AS no_type,
       NOT EXISTS (SELECT 1 FROM organization_countries c WHERE c.organization_id = o.id) AS no_country
FROM organizations o
JOIN document_organizations d ON d.organization_id = o.id
WHERE o.organization_type IS DISTINCT FROM 'country'
GROUP BY o.id
HAVING coalesce(o.description, '') = ''
    OR NOT EXISTS (SELECT 1 FROM organization_countries c WHERE c.organization_id = o.id)
ORDER BY documents DESC, o.canonical_name
LIMIT 10;
```

## Rules

- Reads need no approval; every POST / PATCH / DELETE needs approval of that exact action.
- One organization per run (plus its duplicates). Do not change persons, documents or other
  organizations.
- A wrong NER recognition (wrong type, glued names, junk entity) is a job for
  `/lenie-entity-diagnose`, not for this skill.
- Keep Polish diacritics intact; check what you send for stray `?`.
