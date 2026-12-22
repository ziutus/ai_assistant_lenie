"""Draft and append descriptions from stored text or reviewer-supplied research."""

import json
import os
import re

from library.prompt_templates import resolve_document_analysis_prompt
from library import person_registry, place_registry
from library.db.models import Person

MAX_SOURCE_CHARS = 12000
MAX_DESCRIPTION_CHARS = 4000


def chapter_source(document, entity, position: int) -> str | None:
    """Use the NER editor's chapter numbers and mention matching."""
    from library.entity_service import filter_entities_to_text
    from library.transcript_chapter_boundaries import parse_sections, resolve_chapter_types

    text = document.text or ""
    sections = parse_sections(text)
    if sections[0].heading:
        sections.insert(0, None)  # No preamble: position 0 is absent.
    if position >= len(sections) or (section := sections[position]) is None:
        return None
    if position and resolve_chapter_types(text, document.chapter_types)[position - 1] != "TEMAT":
        return None
    body = section.body.strip()
    kind = entity.entity_type
    matches = filter_entities_to_text({kind: [{
        "text": entity.entity_text, "variants": entity.variants, "scoped_mentions": entity.scoped_mentions,
    }]}, body)[kind]
    if not matches:
        return None
    if len(body) <= MAX_SOURCE_CHARS:
        return body

    forms = matches[0]["chapter_variants"]
    pattern = "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True))
    mention = re.search(rf"(?<!\w)(?:{pattern})", body, re.IGNORECASE)
    start = max(0, mention.start() - MAX_SOURCE_CHARS // 3) if mention else 0
    start = min(start, len(body) - MAX_SOURCE_CHARS)
    return body[start:start + MAX_SOURCE_CHARS]


def _name_fits_mention(mention: str, name: str) -> bool:
    """Like label_matches_mention, but also accepts an inflected mention ("Baszkirowej" -> "Baszkirowa")."""
    if person_registry.label_matches_mention(mention, name):
        return True
    surname = mention.split()[-1].casefold()
    needed = max(4, len(surname) - 3)
    return any(len(os.path.commonprefix([surname, token])) >= needed
               for token in name.casefold().replace("-", " ").split())


def draft_person_name(mention: str, source: str, model: str | None = None, *, provenance: dict | None = None) -> str | None:
    from library.ai import ai_ask
    from library.article_tagging import _tagging_model

    data = json.dumps({"wzmianka": mention, "materiał": source}, ensure_ascii=False)
    prompt = resolve_document_analysis_prompt("entity_research_name", data=data)
    response = ai_ask(prompt.user, model=model or _tagging_model(), temperature=0.0, max_token_count=100,
                      operation="entity_research_name", prompt_version=prompt.label, store_payload=False)
    name = (response.response_text or "").strip()
    if (len(name.splitlines()) != 1 or not 2 <= len(name.split()) <= 6 or len(name) > 500
            or not _name_fits_mention(mention, name)):
        return None
    words = name.split()
    if len(words) == 3 and words[1].casefold().endswith(("owicz", "ewicz", "icz", "owna", "ewna", "iczna")):
        # Enforce the requested omission even when the model keeps the patronymic.
        name = f"{words[0]} {words[2]}"
    if provenance is not None:
        provenance["name"] = prompt.label
    return name


def _source_urls(source: str) -> list[str]:
    """Extract ordered, unique URLs, keeping balanced parentheses in paths."""
    urls = []
    for match in re.finditer(r"https?://[^\s<>\[\]\"'„”«»]+", source, re.IGNORECASE):
        url = match.group()
        depth = 0
        for index, char in enumerate(url):
            if char == "(":
                depth += 1
            elif char == ")":
                if depth == 0:
                    url = url[:index]
                    break
                depth -= 1
        url = url.rstrip(".,;:!?…}")
        if url not in urls:
            urls.append(url)
    return urls


def draft_description(kind: str, name: str, source: str, model: str | None = None, *, provenance: dict | None = None) -> str | None:
    from library.ai import ai_ask
    from library.article_tagging import _tagging_model

    subject = {"persName": "osoby", "orgName": "organizacji"}.get(kind, "miejsca")
    data = json.dumps({"nazwa": name, "materiał": source}, ensure_ascii=False)
    prompt = resolve_document_analysis_prompt("entity_research_description", subject=subject, data=data)
    response = ai_ask(prompt.user, model=model or _tagging_model(), temperature=0.0, max_token_count=700,
                      operation="entity_research_description", prompt_version=prompt.label, store_payload=False)
    description = (response.response_text or "").strip()
    if not description or description.upper() == "BRAK":
        return None
    existing_urls = _source_urls(description)
    added_source = False
    for url in _source_urls(source):
        if url in existing_urls:
            continue
        addition = f"\n{url}" if added_source else f"\n\nŹródła:\n{url}"
        if len(description) + len(addition) <= MAX_DESCRIPTION_CHARS:
            description += addition
            added_source = True
    if provenance is not None:
        provenance["description"] = prompt.label
    return description


def linked_person_id(session, entity) -> int | None:
    links = person_registry.get_document_persons(session, entity.document_id)
    by_mention = {link["raw_mention"]: link for link in links}
    link = by_mention.get(entity.entity_text) or person_registry.person_link_for_mention(
        entity.entity_text, entity.variants, links,
    )
    return link["person_id"] if link else None


def append_description(current: str | None, addition: str) -> str:
    current = current or ""
    # A retry after a lost response must not append the same approved text again.
    if f"\n\n{addition}\n\n" in f"\n\n{current}\n\n":
        return current
    return f"{current}\n\n{addition}" if current else addition


def append_person_description(session, entity, person: Person | None, name: str, addition: str, versions=None) -> int:
    from library.review_prompt_provenance import remember

    creating_identity = False
    if person is None:
        person, creating_identity = person_registry.assign_mention_real_name(
            session, entity, name, require_unique=True, prompt_version=(versions or {}).get("canonical_name"),
        )
        session.refresh(person, with_for_update=True)
    current = person.long_description
    updated = append_description(current, addition)
    if updated != current:
        labels = (person.review_prompt_versions or {}).get("long_description", [])
        person.long_description = updated
        if labels or (versions or {}).get("long_description"):
            remember(person, {"long_description": [*labels, (versions or {}).get("long_description")]})
    if creating_identity and (versions or {}).get("canonical_name") and person.canonical_name == name:
        remember(person, {"canonical_name": versions["canonical_name"]})
    return person.id


def append_place_note(session, name: str, addition: str, versions=None) -> None:
    from library.review_prompt_provenance import remember

    profile = place_registry.upsert_profile(session, name, set_fields=set())
    session.refresh(profile, with_for_update=True)
    updated = append_description(profile.note, addition)
    if updated != profile.note:
        labels = (profile.review_prompt_versions or {}).get("note", [])
        profile.note = updated
        if labels or (versions or {}).get("note"):
            remember(profile, {"note": [*labels, (versions or {}).get("note")]})
