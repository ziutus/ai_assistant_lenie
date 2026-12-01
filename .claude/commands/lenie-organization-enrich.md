---
name: 'lenie-organization-enrich'
description: 'Check and complete one organization of the Lenie registry: duplicates under another translation or abbreviation, canonical name, aliases, description, type, countries and links, with sources; applied only after approval. `--missing` lists organizations with gaps'
---

Follow the shared procedure in `.agents/skills/lenie-organization-enrich/SKILL.md` (read it first). The user's arguments are an organization id, name or `/organizations/<id>` link (optionally a `/ner/<id>` link for context), or `--missing [N]`.
