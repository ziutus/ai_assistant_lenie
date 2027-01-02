"""Resolve NER person mentions to canonical Person entities (NER stage 4).

Pipeline per docs/adr/adr-037-person-registry-dedicated-tables.md: persName candidates (document_entities)
→ alias match against the internal registry → Wikidata (humans only, P31=Q5)
with LLM context disambiguation → pg_trgm fuzzy match against the registry →
document_persons links with a confidence level. Low-confidence links get
confidence=manual_review — they are queued for a human, never silently merged.

Single-word masculine adjectival surnames use a closed oblique suffix list
(-skiego/-skiemu/-skim and -cki/-dzki equivalents) for nominative Wikidata
queries and name guards. The surface mention stays in LLM context, aliases,
raw_mention and entity text. No feminine or multi-word normalization is applied.

Junk guard: a mention that is a single word AND has no Wikidata human match is
skipped entirely (spaCy persName noise: product names like "Hornet",
"Starlinek" — real people are referred to by full name at least once, and the
NER lemma aggregation keeps that form).
"""

import logging
import unicodedata
from textwrap import shorten
from urllib.parse import urlparse

from sqlalchemy import func, select

from library.db.models import DocumentEntity, DocumentPerson, Person, PersonAlias

logger = logging.getLogger(__name__)

CONFIDENCE_WIKIDATA = "wikidata_matched"
CONFIDENCE_ALIAS = "alias_matched"
CONFIDENCE_MANUAL_REVIEW = "manual_review"
CONFIDENCE_MANUAL_CONFIRMED = "manual_confirmed"

# pg_trgm similarity threshold for "possibly the same person" (queued for
# review, not auto-merged)
FUZZY_SIMILARITY_THRESHOLD = 0.5


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def adjectival_surname_nominative(mention: str) -> str:
    """Normalize only single-word masculine -ski/-cki/-dzki oblique forms."""
    if len(mention.split()) != 1:
        return mention
    for ending, nominative in (
        ("skiego", "ski"), ("skiemu", "ski"), ("skim", "ski"),
        ("ckiego", "cki"), ("ckiemu", "cki"), ("ckim", "cki"),
        ("dzkiego", "dzki"), ("dzkiemu", "dzki"), ("dzkim", "dzki"),
    ):
        if mention.lower().endswith(ending) and len(mention) > len(ending):
            return mention[:-len(ending)] + nominative
    return mention


def label_matches_mention(mention: str, label: str) -> bool:
    """Name-consistency guard on the LLM's Wikidata pick.

    The LLM over-confirms on STT-garbled single mentions (live E2E 2026-07-10,
    doc 9216: "demokratas" -> the writer Žemaitė, "Talibanu" -> a Taliban
    commander with an unrelated name). A pick only counts when the last token of
    the mention (>=3 chars, accents stripped) prefixes a token of the label or
    vice versa — "Lepen" matches "Marine Le Pen", "Macrona" matches "Emmanuel
    Macron", "demokratas" does not match "Žemaitė".
    """
    mention_tokens = [t for t in _strip_accents(adjectival_surname_nominative(mention).lower()).split() if len(t) >= 3]
    label_tokens = [t for t in _strip_accents(label.lower()).replace("-", " ").split() if len(t) >= 2]
    label_joined = "".join(label_tokens)
    for m in mention_tokens[-1:]:
        if any(lt.startswith(m) or m.startswith(lt) for lt in label_tokens):
            return True
        if m in label_joined:  # "Lepen" vs "Le Pen"
            return True
    return False


def is_surname_mention(mention: str, label: str) -> bool:
    """A single-word mention counts as a person only when it is the SURNAME of a multi-word label.

    "Tusk"/"Tuska" fits "Donald Tusk"; a bare given name ("Ewa") or a label that is a single word
    does not — a first name alone does not identify anyone, and Wikidata happily returns a human
    for almost any first name (doc 11184, "Pani Ewa").
    """
    label_tokens = _strip_accents(label.lower()).replace("-", " ").split()
    mention_key = _strip_accents(adjectival_surname_nominative(mention).lower()).strip()
    if len(label_tokens) < 2 or len(mention_key) < 3:
        return False
    last = label_tokens[-1]
    return last.startswith(mention_key) or mention_key.startswith(last) or "".join(label_tokens).endswith(mention_key)


# Longest inflectional ending accepted when two name tokens are compared ("Muskiem" vs "Musk",
# "Kowalskiego" vs "Kowalski"). A longer tail is a different surname ("Nowak" vs "Nowakowski").
MAX_INFLECTION_SUFFIX = 3


def _name_tokens(text: str) -> list[str]:
    return [t for t in _strip_accents(text.lower()).replace("-", " ").split() if t]


def _tokens_compatible(mention_token: str, label_token: str) -> bool:
    shorter, longer = sorted((mention_token, label_token), key=len)
    if len(shorter) < 3:
        return mention_token == label_token
    return longer.startswith(shorter) and len(longer) - len(shorter) <= MAX_INFLECTION_SUFFIX


def matches_person_name(mention: str, label: str) -> bool:
    """A mention is a (possibly inflected, possibly partial) form of a person's full name.

    The mention's tokens are compared with the LAST tokens of the label, accents stripped and hyphens
    treated as spaces: "Musk", "Muskiem", "Elon muskiem" all fit "Elon Musk"; "Zabdyra-Jamroza" fits
    "Michał Zabdyr-Jamróz". A bare given name never fits ("Ewa" vs "Ewa Kopacz": the last token is the
    surname), and neither does a mention longer than the label.
    """
    mention_tokens = _name_tokens(mention)
    label_tokens = _name_tokens(label)
    if not mention_tokens or len(mention_tokens) > len(label_tokens):
        return False
    if len(mention_tokens) == 1 and len(mention_tokens[0]) < 3:
        return False
    tail = label_tokens[-len(mention_tokens):]
    return all(_tokens_compatible(m, t) for m, t in zip(mention_tokens, tail))


def _matches_person_names(mention: str, canonical_name: str, aliases) -> bool:
    """Match full names by surname/inflection, but one-word aliases only exactly."""
    return matches_person_name(mention, canonical_name) or any(
        matches_person_name(mention, alias) if len(alias.split()) >= 2
        else mention.casefold() == alias.casefold()
        for alias in aliases
    )


def find_document_person(name: str, people) -> Person | None:
    """The ONE person among those already linked to the document that this mention names.

    Several candidates ("Trump" with Donald and Ivanka in the same document) or none → None, so the
    caller falls back to Wikidata + LLM disambiguation instead of guessing.
    """
    matches: dict[int, Person] = {}
    for person in people:
        if _matches_person_names(name, person.canonical_name, (alias.alias for alias in person.aliases)):
            matches[person.id if person.id is not None else id(person)] = person
    return next(iter(matches.values())) if len(matches) == 1 else None


def person_link_for_mention(entity_text: str, variants, links: list[dict]) -> dict | None:
    """The document's person link a persName entity belongs to when no link carries its exact text.

    One link exists per (document, person) and keeps only the FIRST mention as ``raw_mention``, so the
    other forms of the same person ("Musk", "Elona Muska", "Zabdyra-Jamroza") would show as unresolved.
    ``links`` are ``get_document_persons()`` items; the entity text and its spelling variants are tried,
    and only an unambiguous match (one person) counts.
    """
    people: dict[int, dict] = {}
    for link in links:
        if any(_matches_person_names(form, link["canonical_name"], link.get("aliases", []))
               for form in (entity_text, *(variants or []))):
            people[link["person_id"]] = link
    return next(iter(people.values())) if len(people) == 1 else None


def _persons_linked_to_document(session, document_id: int) -> list[Person]:
    return list(
        session.query(Person)
        .join(DocumentPerson, DocumentPerson.person_id == Person.id)
        .filter(DocumentPerson.document_id == document_id)
        .all()
    )


def document_links_of_entity(session, entity: DocumentEntity) -> list[DocumentPerson]:
    """The person links of one persName row; the link stored under the row's own text comes first.

    A link keeps only the FIRST mention as ``raw_mention``, which may be another spelling than the row's text
    ("Gadiy Eisenkot" for the row "Gadi Eisenkot"), so the row's variants count too — except a spelling that
    another persName row of the document also carries, whose link may be that row's.
    """
    own = entity.entity_text.casefold()
    forms = {form.casefold() for form in (entity.variants or [])} - {own}
    if forms:
        for row in session.scalars(select(DocumentEntity).where(
            DocumentEntity.document_id == entity.document_id, DocumentEntity.entity_type == "persName",
            DocumentEntity.id != entity.id,
        )).all():
            forms -= {form.casefold() for form in (row.entity_text, *(row.variants or []))}
    links = session.scalars(select(DocumentPerson).where(DocumentPerson.document_id == entity.document_id)).all()
    return sorted((link for link in links if link.raw_mention.casefold() in forms | {own}),
                  key=lambda link: link.raw_mention.casefold() != own)


class AmbiguousPersonNameError(ValueError):
    """A name or alias matches more than one person."""


def find_by_alias(session, name: str, *, require_unique: bool = False) -> Person | None:
    """Exact (case-insensitive) match on canonical name or any alias."""
    lowered = name.strip().lower()
    if require_unique:
        alias_ids = select(PersonAlias.person_id).where(func.lower(PersonAlias.alias) == lowered)
        matches = session.scalars(select(Person).where(
            (func.lower(Person.canonical_name) == lowered) | Person.id.in_(alias_ids),
        ).limit(2)).all()
        if len(matches) > 1:
            raise AmbiguousPersonNameError
        return matches[0] if matches else None
    person = session.execute(
        select(Person).where(func.lower(Person.canonical_name) == lowered)
    ).scalars().first()
    if person is not None:
        return person
    alias = session.execute(
        select(PersonAlias).where(func.lower(PersonAlias.alias) == lowered)
    ).scalars().first()
    return alias.person if alias is not None else None


def find_fuzzy_candidate(session, name: str) -> Person | None:
    """Best pg_trgm match above threshold, canonical names and aliases alike."""
    person = session.execute(
        select(Person)
        .where(func.similarity(Person.canonical_name, name) > FUZZY_SIMILARITY_THRESHOLD)
        .order_by(func.similarity(Person.canonical_name, name).desc())
        .limit(1)
    ).scalars().first()
    if person is not None:
        return person
    alias = session.execute(
        select(PersonAlias)
        .where(func.similarity(PersonAlias.alias, name) > FUZZY_SIMILARITY_THRESHOLD)
        .order_by(func.similarity(PersonAlias.alias, name).desc())
        .limit(1)
    ).scalars().first()
    return alias.person if alias is not None else None


def _add_alias(session, person: Person, alias: str) -> None:
    existing = {a.alias.lower() for a in person.aliases}
    if alias.lower() not in existing and alias.lower() != person.canonical_name.lower():
        session.add(PersonAlias(person=person, alias=alias))


def add_person_alias(session, person: Person, alias: str) -> bool:
    """Manually register an alias (e.g. a podcast nickname) for a person.

    Returns False when the alias already exists (or equals the canonical
    name) — the next mention of it resolves via alias_matched either way.
    """
    before = len(person.aliases)
    _add_alias(session, person, alias)
    session.flush()
    return len(person.aliases) > before


MAX_PERSON_LINKS = 20


def assign_mention_real_name(
    session, entity: DocumentEntity, name: str, *, require_unique: bool = False,
    prompt_version: str | None = None,
) -> tuple[Person, bool]:
    """Resolve or create a person for a manually identified mention, without committing."""
    person = find_by_alias(session, name, require_unique=require_unique)
    created = person is None
    if person is None:
        person = Person(canonical_name=name)
        session.add(person)
        session.flush()
    for form in dict.fromkeys([entity.entity_text, *(entity.variants or [])]):
        add_person_alias(session, person, form)
    links = document_links_of_entity(session, entity)
    if not links:
        _link(session, entity.document_id, person, entity.entity_text, CONFIDENCE_MANUAL_CONFIRMED,
              prompt_version=prompt_version)
    for link in links:
        if link.person_id != person.id:
            merge_review_link(session, link, person, prompt_version=prompt_version)
        else:
            link.confidence = CONFIDENCE_MANUAL_CONFIRMED
            link.prompt_version = None
    return person, created


def normalize_person_links(raw) -> list[dict]:
    """Validate the `links` payload: a list of {"url", "label"?} with http(s) URLs.

    Raises ValueError with a Polish message. Duplicate URLs are dropped; an empty
    label stays empty (the UI falls back to the host name).
    """
    if not isinstance(raw, list):
        raise ValueError("links musi być listą")
    if len(raw) > MAX_PERSON_LINKS:
        raise ValueError(f"Maksymalnie {MAX_PERSON_LINKS} linków")
    result: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict):
            raise ValueError("Każdy link musi być obiektem {url, label}")
        url = str(item.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Nieprawidłowy adres URL: {url or '(pusty)'}")
        if url in seen:
            continue
        seen.add(url)
        result.append({"url": url, "label": str(item.get("label") or "").strip()[:100]})
    return result


def _link(session, document_id: int, person: Person, raw_mention: str, confidence: str, *,
          prompt_version: str | None = None) -> bool:
    """Create the document<->person link unless one already exists. True if created."""
    existing = session.execute(
        select(DocumentPerson).where(
            DocumentPerson.document_id == document_id,
            DocumentPerson.person_id == person.id,
        )
    ).scalars().first()
    if existing is not None:
        return False
    session.add(DocumentPerson(
        document_id=document_id, person_id=person.id,
        raw_mention=raw_mention, confidence=confidence, prompt_version=prompt_version,
    ))
    return True


def merge_entities_of_same_person(session, document_id: int) -> list[tuple[str, str]]:
    """Fold the persName entity rows of one document that resolve to the same person into one row.

    NER gives a separate row per lemma ("Michał Zabdyr-Jamróz", "Zabdyr-Jamróz", "Zabdyra-Jamroza"), so one
    person showed up as several chips. Rows are grouped by the person they resolve to (the link whose
    ``raw_mention`` is the row's text, else an unambiguous name match — the same rule the entity view uses).
    In a group of two or more the row spelled like the canonical name survives (else the most mentioned
    one, renamed to the canonical name unless that would collide); the others fold into it — counts are
    summed, their texts and spellings become variants, so highlighting keeps working. ``source='manual'``
    rows are never folded away. Idempotent: a merged document has one row per person. Returns
    ``[(folded text, surviving text)]``; the caller owns the transaction.
    """
    from library.entity_service import merge_document_entities

    entities = (
        session.query(DocumentEntity)
        .filter(DocumentEntity.document_id == document_id, DocumentEntity.entity_type == "persName")
        .all()
    )
    links = get_document_persons(session, document_id)
    link_by_mention = {link["raw_mention"].casefold(): link for link in links}

    groups: dict[int, list[DocumentEntity]] = {}
    for entity in entities:
        link = link_by_mention.get(entity.entity_text.casefold()) or person_link_for_mention(
            entity.entity_text, entity.variants, links)
        if link is not None:
            groups.setdefault(link["person_id"], []).append(entity)

    canonical_by_person = {link["person_id"]: link["canonical_name"] for link in links}
    taken_texts = {entity.entity_text.casefold() for entity in entities}
    merged: list[tuple[str, str]] = []
    for person_id, group in groups.items():
        if len(group) < 2:
            continue
        canonical = canonical_by_person[person_id]
        target = next((e for e in group if e.entity_text.casefold() == canonical.casefold()), None)
        if target is None:
            target = max(group, key=lambda e: ((e.mention_count or 0), len(e.entity_text)))
            if target.source != "manual" and canonical.casefold() not in taken_texts:
                old_text = target.entity_text
                taken_texts.discard(old_text.casefold())
                taken_texts.add(canonical.casefold())
                target.variants = list(dict.fromkeys([old_text, *(target.variants or [])]))
                target.entity_text = canonical
        for source in group:
            if source is target or source.source == "manual":
                continue
            merge_document_entities(source, target, target_source=target.source)
            merged.append((source.entity_text, target.entity_text))
            session.delete(source)
    if merged:
        session.flush()
    return merged


def _territory_people(session, doc) -> list[dict]:
    """People tied to the document's countries/regions; empty (and fail-soft) without territory tags."""
    try:
        from library.person_territories import persons_for_territories, territories_of_tags

        territories = territories_of_tags(getattr(doc, "tags", None))
        return persons_for_territories(session, territories) if territories else []
    except Exception:
        logger.exception("territory people lookup failed for document %s", getattr(doc, "id", None))
        return []


def resolve_document_persons(
    session, doc, text: str, progress_callback=None, only_names: list[str] | None = None,
) -> dict:
    """Resolve the document's persName entities into document_persons links.

    ``only_names`` limits the pass to entities with exactly these texts (a single converted mention).
    Queues changes on the session without committing (caller owns the
    transaction). Returns {"linked": [(name, canonical, confidence)], "skipped": [names]}.
    """
    from library.llm_usage.context import document_usage_context

    try:
        from library.pseudonym_detector import detect_pseudonyms

        pseudonyms = {pair["pseudonym"].casefold(): pair["person"] for pair in detect_pseudonyms(text)}
    except Exception:
        logger.exception("Failed to detect pseudonyms for document %s", doc.id)
        pseudonyms = {}

    with document_usage_context(doc.id):
        from library import org_nominative
        from library.prompt_templates import load_active_prompt
        from library.wikidata_client import search_persons
        from library.person_life_dates import fill_life_dates
        from library.wikidata_life_dates import life_dates_for_qid

        entities = (
            session.query(DocumentEntity)
            .filter(
                DocumentEntity.document_id == doc.id,
                DocumentEntity.entity_type == "persName",
            )
            .all()
        )
        if only_names is not None:
            wanted = {name.strip().casefold() for name in only_names}
            entities = [ent for ent in entities if ent.entity_text.strip().casefold() in wanted]

        # Full names first, so a later "Musk" / "Zabdyra-Jamroza" can be tied to the person
        # that "Elon Musk" / "Michał Zabdyr-Jamróz" already resolved to in this document.
        entities = sorted(entities, key=lambda e: -len(e.entity_text.split()))

        linked: list[tuple[str, str, str]] = []
        skipped: list[str] = []
        document_people: list[Person] | None = None  # loaded lazily, extended as links are made
        territory_people: list[dict] | None = None  # people tied to the document's countries, lazily
        template = None
        nominative_calls = 0
        for index, ent in enumerate(entities, start=1):
            if progress_callback is not None:
                progress_callback(index, len(entities))
            name = ent.entity_text.strip()

            # 1. Known full alias/canonical name — cheapest, no network. A bare
            # surname is context-dependent ("Trump" may mean Donald, Donald Jr.,
            # Ivanka, ...), so it must go through contextual disambiguation below.
            person = find_by_alias(session, name) if len(name.split()) >= 2 else None
            if person is not None:
                if _link(session, doc.id, person, name, CONFIDENCE_ALIAS):
                    linked.append((name, person.canonical_name, CONFIDENCE_ALIAS))
                    if document_people is not None:
                        document_people.append(person)
                continue

            if name.casefold() in pseudonyms:
                if document_people is None:
                    document_people = _persons_linked_to_document(session, doc.id)
                # The detector may take a capitalized sentence-initial word ("Zginął Andrija Osipowa") into the
                # name, so shorter tails of it (down to two words) are tried as well.
                words = pseudonyms[name.casefold()].split()
                person = next((
                    found for start in range(0, max(len(words) - 1, 1))
                    if (found := find_document_person(" ".join(words[start:]), document_people)) is not None
                ), None)
                if person is not None:
                    _link(session, doc.id, person, name, CONFIDENCE_ALIAS)
                    linked.append((name, person.canonical_name, CONFIDENCE_ALIAS))
                    _add_alias(session, person, name)
                    continue

            # 1b. The mention is a form of someone already linked to THIS document: the surname alone
            # ("Musk"), an inflected form ("Elon muskiem", "Zabdyra-Jamroza"). Only an unambiguous
            # match counts; several candidates fall through to the Wikidata + LLM disambiguation.
            if document_people is None:
                document_people = _persons_linked_to_document(session, doc.id)
            person = find_document_person(name, document_people)
            if person is not None:
                _link(session, doc.id, person, name, CONFIDENCE_ALIAS)  # no-op when already linked
                linked.append((name, person.canonical_name, CONFIDENCE_ALIAS))
                continue

            # 1c. The mention fits exactly ONE person tied to the document's countries/regions
            # (person_territories): "Hadi" in a Yemen text is Abd Rabu Mansur Hadi.
            if territory_people is None:
                territory_people = _territory_people(session, doc)
            if territory_people:
                from library.person_territory_match import find_territory_person_forms

                found = find_territory_person_forms(name, ent.variants, territory_people)
                person = session.get(Person, found["id"]) if found else None
                if person is not None:
                    if _link(session, doc.id, person, name, CONFIDENCE_ALIAS):
                        _add_alias(session, person, name)
                        linked.append((name, person.canonical_name, CONFIDENCE_ALIAS))
                        document_people.append(person)
                    continue

            # 2. Wikidata humans + LLM context disambiguation
            lookup_name = name
            candidates = search_persons(adjectival_surname_nominative(name))
            # 2a. Nothing found for an inflected full name ("Alexandrem Stubbem"): ask for its nominative
            # and accept it only when the registry or Wikidata knows the person under it.
            if not candidates and len(name.split()) >= 2 and nominative_calls < org_nominative.MAX_CALLS_PER_DOCUMENT:
                nominative_calls += 1
                nominative = org_nominative.propose_nominative(
                    name, document_id=doc.id, task=org_nominative.PERSON_TASK,
                )
                if nominative:
                    person = find_by_alias(session, nominative)
                    if person is not None:
                        if _link(session, doc.id, person, name, CONFIDENCE_ALIAS):
                            _add_alias(session, person, name)
                            linked.append((name, person.canonical_name, CONFIDENCE_ALIAS))
                            if document_people is not None:
                                document_people.append(person)
                        continue
                    lookup_name = nominative
                    candidates = search_persons(nominative)
            if len(name.split()) < 2:
                # A lone word is only usable as a surname (see is_surname_mention).
                candidates = [c for c in candidates if is_surname_mention(name, c["label"])]
            if candidates:
                from library.article_tagging import confirm_person_with_llm

                # Namesakes: exactly one candidate is a known person of the document's territory
                qid = None
                provenance = {}
                if territory_people:
                    from library.person_territory_match import pick_wikidata_by_territory

                    qid = pick_wikidata_by_territory(candidates, territory_people)
                if not qid:
                    reference_date = getattr(doc, "published_on", None)
                    ingested_at = getattr(doc, "ingested_at", None)
                    if not reference_date and ingested_at:
                        reference_date = ingested_at.date()
                    if template is None:
                        template = load_active_prompt("place_candidate_selection", "place_candidate_selection")
                    qid = confirm_person_with_llm(
                        text, doc.title or "", lookup_name, candidates, reference_date=reference_date,
                        template=template, provenance=provenance,
                    )
                    # The historical periods are a second chance only: given up front they replaced correct
                    # people of today with older namesakes (docs 10480, 11321).
                    if qid is None:
                        from library.content_period import historical_periods

                        periods = historical_periods(session, doc, [name, *(ent.variants or [])])
                        if periods:
                            qid = confirm_person_with_llm(
                                text, doc.title or "", lookup_name, candidates, reference_date=reference_date,
                                periods=periods, template=template, provenance=provenance,
                            )
                if qid:
                    chosen = next(c for c in candidates if c["qid"] == qid)
                    if not label_matches_mention(lookup_name, chosen["label"]):
                        logger.info("rejecting LLM pick %s (%r) for mention %r — name mismatch",
                                    qid, chosen["label"], name)
                        qid = None
                if qid:
                    person = session.execute(
                        select(Person).where(Person.wikidata_qid == qid)
                    ).scalars().first()
                    if person is None:
                        # A local row may predate Wikidata enrichment. Reuse the
                        # exact full label instead of creating a duplicate row.
                        person = find_by_alias(session, chosen["label"])
                        if person is not None and person.wikidata_qid not in (None, qid):
                            person = None
                    if person is None:
                        person = Person(
                            canonical_name=chosen["label"],
                            wikidata_qid=qid,
                            wikipedia_url=chosen.get("wikipedia_url"),
                            description=chosen["description"] or None,
                        )
                        fill_life_dates(person, life_dates_for_qid(qid))
                        session.add(person)
                        session.flush()
                    else:
                        if not person.birth_date:
                            fill_life_dates(person, life_dates_for_qid(qid))
                        if person.wikidata_qid is None:
                            person.wikidata_qid = qid
                        if not person.wikipedia_url and chosen.get("wikipedia_url"):
                            person.wikipedia_url = chosen["wikipedia_url"]
                        if not person.description and chosen["description"]:
                            person.description = chosen["description"]
                    _add_alias(session, person, name)
                    if _link(session, doc.id, person, name, CONFIDENCE_WIKIDATA,
                             prompt_version=provenance.get("prompt_version")):
                        linked.append((name, person.canonical_name, CONFIDENCE_WIKIDATA))
                        document_people.append(person)
                    continue

            # 2b. A mangled name (speech-to-text slip) that sounds like exactly one person of the document's
            # territory: only a proposal, queued for review like a fuzzy match.
            if territory_people:
                from library.person_territory_match import find_territory_person_forms

                found = find_territory_person_forms(name, ent.variants, territory_people, mangled=True)
                person = session.get(Person, found["id"]) if found else None
                if person is not None:
                    if _link(session, doc.id, person, name, CONFIDENCE_MANUAL_REVIEW):
                        linked.append((name, person.canonical_name, CONFIDENCE_MANUAL_REVIEW))
                        document_people.append(person)
                    continue

            # 3. Junk guard: a single word that is not the surname of a Wikidata human
            # (a bare given name such as "Ewa", spaCy noise like "Hornet") is skipped
            if len(name.split()) < 2:
                skipped.append(name)
                continue

            # 4. Internal registry fuzzy match — possible variant of a known person,
            #    queued for review instead of auto-merging
            person = find_fuzzy_candidate(session, name)
            if person is not None:
                if _link(session, doc.id, person, name, CONFIDENCE_MANUAL_REVIEW):
                    linked.append((name, person.canonical_name, CONFIDENCE_MANUAL_REVIEW))
                    document_people.append(person)
                continue

            # 5. New, unknown person (no Wikidata entry — local/less-known figure)
            person = Person(canonical_name=name)
            session.add(person)
            session.flush()
            if _link(session, doc.id, person, name, CONFIDENCE_MANUAL_REVIEW):
                linked.append((name, person.canonical_name, CONFIDENCE_MANUAL_REVIEW))
                document_people.append(person)

        # One chip per person: fold the rows of the same person. Cosmetic, so a failure only rolls back
        # its own savepoint and never costs the links made above. A single converted mention
        # (only_names) leaves the rest of the document alone.
        merged: list[tuple[str, str]] = []
        if only_names is None:
            try:
                with session.begin_nested():
                    merged = merge_entities_of_same_person(session, doc.id)
            except Exception:
                logger.exception("merging entities of the same person failed for document %s", doc.id)
                merged = []

        logger.info("person resolution doc=%s: linked=%d skipped=%d merged=%d",
                    doc.id, len(linked), len(skipped), len(merged))
        return {"linked": linked, "skipped": skipped, "merged": merged}


def list_manual_review(session) -> list[dict]:
    """manual_review queue for the review UI — oldest first, with document context."""
    rows = (
        session.query(DocumentPerson)
        .filter(DocumentPerson.confidence == CONFIDENCE_MANUAL_REVIEW)
        .order_by(DocumentPerson.created_at)
        .all()
    )
    return [
        {
            "link_id": r.id,
            "document_id": r.document_id,
            "document_title": r.document.title if r.document else None,
            "document_type": r.document.document_type if r.document else None,
            "person_id": r.person_id,
            "canonical_name": r.person.canonical_name,
            "description": r.person.description,
            "wikidata_qid": r.person.wikidata_qid,
            "wikipedia_url": r.person.wikipedia_url,
            "aliases": [a.alias for a in r.person.aliases],
            "raw_mention": r.raw_mention,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def _delete_person_if_orphaned(session, person_id: int) -> bool:
    """Delete the Person row when no document_persons links point at it anymore.

    A person created only by a rejected/merged mention has no reason to stay in
    the registry — leaving it would make future fuzzy matches queue against a
    ghost entry.
    """
    remaining = session.execute(
        select(func.count()).select_from(DocumentPerson).where(DocumentPerson.person_id == person_id)
    ).scalar()
    if remaining:
        return False
    from library.db.models import DocumentOfficeMention
    if session.scalar(select(func.count()).select_from(DocumentOfficeMention).where(
            DocumentOfficeMention.person_id == person_id)):
        return False
    from library.entity_relations_service import has_relations
    if has_relations(session, "person", person_id):
        return False
    person = session.get(Person, person_id)
    if person is None:
        return False
    session.delete(person)
    return True


def approve_review_link(session, link: DocumentPerson) -> dict:
    """Human confirmed the mention belongs to the linked person."""
    link.confidence = CONFIDENCE_MANUAL_CONFIRMED
    link.prompt_version = None
    return {"action": "approve", "link_id": link.id, "person_id": link.person_id}


def reject_review_link(session, link: DocumentPerson) -> dict:
    """Human rejected the link — delete it; drop the person too if orphaned."""
    link_id, person_id = link.id, link.person_id
    session.delete(link)
    session.flush()
    person_deleted = _delete_person_if_orphaned(session, person_id)
    return {"action": "reject", "link_id": link_id, "person_id": person_id,
            "person_deleted": person_deleted}


def reject_entity_links(session, entity: DocumentEntity) -> list[dict]:
    """Drop every person link of a persName row that is removed or changes its type."""
    return [reject_review_link(session, link) for link in document_links_of_entity(session, entity)]


def merge_entity_links(session, source: DocumentEntity, target: DocumentEntity) -> None:
    """Re-point the links of a person row folded into another row of the same document.

    The target's person comes from its own links, else from the unambiguous name match the entity view uses.
    Without one the source links are dropped, as there is nobody to re-point them at.
    """
    target_links = document_links_of_entity(session, target)
    target_ids = {link.id for link in target_links}
    source_links = [link for link in document_links_of_entity(session, source) if link.id not in target_ids]
    if not source_links:
        return
    person_id = target_links[0].person_id if target_links else None
    if person_id is None:
        source_ids = {link.id for link in source_links}
        others = [link for link in get_document_persons(session, target.document_id)
                  if link["link_id"] not in source_ids]
        match = person_link_for_mention(target.entity_text, target.variants, others)
        person_id = match["person_id"] if match else None
    for link in source_links:
        if person_id is None:
            reject_review_link(session, link)
        elif link.person_id == person_id:
            session.delete(link)
        else:
            merge_review_link(session, link, session.get(Person, person_id))


def merge_review_link(session, link: DocumentPerson, target: Person, *, prompt_version: str | None = None) -> dict:
    """Human says the mention is really the target person.

    Re-points the link at the target (manual_confirmed), records the raw
    mention and the source person's canonical name as target aliases (so the
    next occurrence resolves via alias_matched without review), and deletes
    the source person when nothing links to it anymore. When the document
    already links to the target, the reviewed link is dropped instead of
    re-pointed (document_id+person_id is unique).
    """
    if target.id == link.person_id:
        raise ValueError("target_person_id points at the same person")

    source = session.get(Person, link.person_id)
    _add_alias(session, target, link.raw_mention)
    if source is not None:
        _add_alias(session, target, source.canonical_name)

    existing = session.execute(
        select(DocumentPerson).where(
            DocumentPerson.document_id == link.document_id,
            DocumentPerson.person_id == target.id,
        )
    ).scalars().first()
    link_id, source_person_id = link.id, link.person_id
    if existing is not None:
        session.delete(link)
    else:
        link.person_id = target.id
        link.confidence = CONFIDENCE_MANUAL_CONFIRMED
        link.prompt_version = prompt_version
    session.flush()
    remaining = session.scalar(select(func.count()).select_from(DocumentPerson).where(
        DocumentPerson.person_id == source_person_id))
    if not remaining:
        from library.entity_relations_service import absorb_relations
        absorb_relations(session, "person", source_person_id, target.id)
        from library.db.models import DocumentOfficeMention
        from sqlalchemy import update
        session.execute(update(DocumentOfficeMention).where(
            DocumentOfficeMention.person_id == source_person_id).values(
                person_id=target.id, person_name=target.canonical_name, wikidata_qid=target.wikidata_qid))
    person_deleted = _delete_person_if_orphaned(session, source_person_id)
    return {"action": "merge", "link_id": link_id, "person_id": target.id,
            "source_person_id": source_person_id, "person_deleted": person_deleted,
            "link_dropped_as_duplicate": existing is not None}


def get_document_persons(session, document_id: int) -> list[dict]:
    """Person links for a document, for the API/UI."""
    rows = (
        session.query(DocumentPerson)
        .filter(DocumentPerson.document_id == document_id)
        .all()
    )
    return [
        {
            "link_id": r.id,
            "person_id": r.person_id,
            "raw_mention": r.raw_mention,
            "canonical_name": r.person.canonical_name,
            "description": r.person.description,
            "long_description_excerpt": (
                shorten(r.person.long_description or "", width=500, placeholder="…") or None
                if not (r.person.description or "").strip() else None
            ),
            "wikidata_qid": r.person.wikidata_qid,
            "wikipedia_url": r.person.wikipedia_url,
            "confidence": r.confidence,
            "aliases": [alias.alias for alias in r.person.aliases],
        }
        for r in rows
    ]
