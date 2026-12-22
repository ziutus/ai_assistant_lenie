---
name: 'lenie-product-enrich'
description: 'Describe one product or system of a Lenie document (productName entity, e.g. a radar, missile or satellite network) from the chapter that mentions it and from web sources; check the spelling; save the description only after approval. `--missing` lists products without a description'
---

Follow the shared procedure in `.agents/skills/lenie-product-enrich/SKILL.md` (read it first). The user's arguments are a product name or `/products/<name>` link, optionally with a `/ner/<doc>/<chapter>` link for context, or `--missing [N]`.
