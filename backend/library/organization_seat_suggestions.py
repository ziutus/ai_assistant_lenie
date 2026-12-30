"""Read-only headquarters suggestions from explicit local evidence."""

import re

from sqlalchemy import select

from library.country_adjectives import country_from_adjective
from library.country_gazetteer import canonical_country_name, country_tag_for
from library.db.models import Document, DocumentEntity, DocumentOrganization
from library.entity_text import document_ner_text

_INSTITUTION = re.compile(r"(?:agencj\w+|centrum|instytut\w*|urząd|urzędu|ministerstw\w+)\b", re.IGNORECASE)
_COUNTRY_WORD = r"[A-ZĄĆĘŁŃÓŚŹŻ][^\W\d_]*"
_FOUNDER = re.compile(rf"(?P<country>{_COUNTRY_WORD}(?:[ \t]+{_COUNTRY_WORD}){{0,3}})"
                      r"[ \t]+(?:właśnie[ \t]+)?(?:tworzy|powołuje|utworzyła|powołała|utworzył|powołał)"
                      r"[ \t]+(?:swój|swoją|swoje)[ \t]+$")
_HEAD_ADJECTIVE = re.compile(r"(?P<word>[^\W\d_]+)[ \t]+$")
_EXPLICIT_SEAT = re.compile(rf"[ \t]+ma[ \t]+siedzibę[ \t]+(?:w|we)[ \t]+"
                            rf"(?P<country>{_COUNTRY_WORD}(?:[ \t]+{_COUNTRY_WORD}){{0,3}})")
MAX_DOCUMENTS = 12
MAX_TEXT = 100_000


def seat_evidence(text, forms):
    """Yield a country and literal quote when the wording identifies this institution."""
    forms = sorted({form for form in forms if len(form) >= 3}, key=lambda form: (-len(form), form))
    if not forms:
        return
    names = "|".join(re.escape(form) for form in forms)
    for match in re.finditer(rf"(?<!\w)(?:{names})(?!\w)", text, re.IGNORECASE):
        explicit = _EXPLICIT_SEAT.match(text, match.end())
        if explicit and (country := canonical_country_name(explicit["country"])):
            yield country, text[match.start():explicit.end()]
        # A country adjective directly modifying a named institution is a
        # suggestion. Countries elsewhere in the sentence do not count.
        prefix = text[max(0, match.start() - 115):match.start()]
        if _INSTITUTION.match(match[0]):
            adjective = _HEAD_ADJECTIVE.search(prefix)
            if adjective and not re.search(r"\b(?:i|oraz)\s+$", prefix[:adjective.start()], re.IGNORECASE):
                country = country_from_adjective(adjective["word"])
                if country:
                    yield country, prefix[adjective.start():] + match[0]
                    continue
            if (founder := _FOUNDER.search(prefix)) and (country := canonical_country_name(founder["country"])):
                yield country, prefix[founder.start():] + match[0]
        elif (head := re.match(r"([^\W\d_]+)[ \t]+", match[0])) and _INSTITUTION.match(match[0], head.end()):
            if country := country_from_adjective(head[1]):
                yield country, match[0]


def headquarters_suggestions(session, organization_id):
    """Derive proposals after NER without assigning a seat or calling a model."""
    rows = session.execute(
        select(Document, DocumentEntity)
        .join(DocumentOrganization, DocumentOrganization.document_id == Document.id)
        .join(DocumentEntity, DocumentEntity.id == DocumentOrganization.document_entity_id)
        .where(DocumentOrganization.organization_id == organization_id)
        .order_by(Document.id.desc())
        .limit(MAX_DOCUMENTS)
    ).all()
    suggestions = {}
    for document, entity in rows:
        for country, quote in seat_evidence(document_ner_text(document)[:MAX_TEXT], [entity.entity_text, *(entity.variants or [])]):
            if tag := country_tag_for(country):
                slug = tag.removeprefix("kraj-")
                suggestions.setdefault(slug, {
                    "country_slug": slug, "name_pl": country, "document_id": document.id, "quote": quote,
                })
    return list(suggestions.values())[:3]
