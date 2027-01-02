"""Resolution and review of office mentions. No LLM calls."""
import hashlib
import json
import logging
import re
from datetime import date

from sqlalchemy import delete, select

from library.country_gazetteer import slug_to_name
from library.db.models import DocumentOfficeMention, DocumentPerson, DocumentTimePeriod, Person, PersonAlias
from library.office_holders import OfficeLookupError, holders
from library.office_vocabulary import OPTIONAL_COUNTRY, VOCABULARY, detect_mentions, sentence_at
from library.person_registry import find_document_person, matches_person_name
from library.relation_extraction import normalized
from library.text_functions import detect_chapters
from library.timeline_events import _editor_chapter

logger = logging.getLogger(__name__)


# The only texts the API returns for a refused request or a failed lookup: exception messages never reach a client.
INPUT_MESSAGES = {
    "year": "Rok musi mieścić się w zakresie 1800–rok publikacji + 1",
    "fields": "Nieznane lub nieprawidłowe pola",
    "mention": "Nieprawidłowe stanowisko lub rozdział",
    "phrase": "Fraza nie występuje w rozdziale",
    "country": "Wybierz znany kraj (slug tagu kraj-)",
    "chancellor": "Kanclerz: wybierz Niemcy lub Austrię",
    "quote": "Cytat musi zawierać frazę i występować w rozdziale",
    "json": "Wymagany obiekt JSON",
    "chapter": "Nieprawidłowy rozdział",
    "one_person": "Wybierz jedną osobę",
    "candidate": "Wybierz osobę z listy kandydatów",
    "person": "Nieprawidłowa osoba",
    "status": "Nieprawidłowy status",
    "no_person": "Najpierw wybierz rozpoznaną osobę",
    "ids": "Podaj niepustą listę identyfikatorów wystąpień (najwyżej 200)",
}
MAX_BULK = 200
# Start of ``evidence`` of a proposal confirmed without a reviewer (the panel labels it).
AUTO_CONFIRMED = "nazwisko w tekście i Wikidata"
_NAME_WORD = r"(?:[A-ZĄĆĘŁŃÓŚŹŻ][\w'’-]*|de|van|von|der|al)"
LOOKUP_WARNING = "Nie udało się pobrać danych Wikidata"


class OfficeInputError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def mention_hash(phrase, quote):
    return hashlib.sha256((phrase + "\0" + quote).encode()).hexdigest()


def period_position(text, editor_position):
    chapters = detect_chapters(text)
    if not chapters:
        return None
    headings = list(re.finditer(r"^##\s+", text, re.M))
    offset = headings[editor_position - 1].start() if editor_position else 0
    return next((ch["position"] for ch in chapters if ch["char_start"] <= offset < ch["char_end"]), None)


def time_reference(sentence, manual_year, publication, period=None):
    upper = publication.year + 1 if publication else date.today().year + 1
    if manual_year is not None:
        if type(manual_year) is not int or not 1800 <= manual_year <= upper:
            raise OfficeInputError("year")
        return date(manual_year, 1, 1), date(manual_year, 12, 31), "manual_year", f"rok {manual_year} wskazany ręcznie"
    pattern = r"\b(?:w|od|do|z|przed|po|roku)\s+(\d{4})\b|\b(\d{4})\s*(?:r\.|roku\b)"
    years = {int(a or b) for a, b in re.findall(pattern, sentence, re.I)}
    if len(years) == 1 and 1800 <= next(iter(years)) <= upper:
        year = years.pop()
        return date(year, 1, 1), date(year, 12, 31), "explicit_year", f"rok {year} w zdaniu"
    if period is not None and period.confidence != "low" and publication:
        start, end = period.subject_period_start_year, period.subject_period_end_year
        if start and end and 1 <= start <= end < publication.year - 1:
            return date(start, 1, 1), date(end, 12, 31), "chapter_period", f"okres rozdziału {start}–{end}"
    if publication:
        return publication, publication, "publication_date", f"przypuszczenie z daty publikacji {publication.isoformat()}"
    return None, None, "unknown", "brak daty odniesienia"


def match_person(session, candidate):
    direct = session.scalars(select(Person).where(Person.wikidata_qid == candidate["qid"])).all()
    if direct:
        return direct[0].id if len(direct) == 1 else None
    wanted = normalized(candidate["name"])
    ids = {p.id for p in session.scalars(select(Person)) if normalized(p.canonical_name) == wanted}
    ids.update(a.person_id for a in session.scalars(select(PersonAlias)) if normalized(a.alias) == wanted)
    if len(ids) == 1:
        person = session.get(Person, ids.pop())
        if person.wikidata_qid in (None, "", candidate["qid"]):
            return person.id
    return None


def names_after(quote, phrase):
    """For every occurrence of the phrase that a name follows: its word prefixes, longest first."""
    found = []
    plain = quote.replace("**", "")
    for match in re.finditer(re.escape(phrase.replace("**", "")), plain):
        following = re.match(rf",?\s+({_NAME_WORD}(?:[ \t\xa0]+{_NAME_WORD}){{0,3}})", plain[match.end():])
        if following:
            words = following[1].split()
            found.append([" ".join(words[:n]) for n in range(len(words), 0, -1)])
    return found


def compare_with_text(session, doc, row, candidate):
    """``(True, None)`` when the text itself names the candidate next to the office,
    ``(False, name)`` when it names another person of this document, else ``(False, None)``."""
    mentions = names_after(row.anchor_quote, row.phrase)
    if not mentions:
        return False, None
    person = session.get(Person, candidate["person_id"]) if candidate.get("person_id") else None
    names = [candidate["name"]]
    if person:
        names += [person.canonical_name, *(a.alias for a in person.aliases if len(a.alias.split()) > 1)]
    if all(any(matches_person_name(prefix, name) for prefix in prefixes for name in names) for prefixes in mentions):
        return True, None
    people = session.scalars(select(Person).join(DocumentPerson, DocumentPerson.person_id == Person.id)
                             .where(DocumentPerson.document_id == doc.id)).all()
    for prefixes in mentions:
        for prefix in prefixes:
            other = find_document_person(prefix, people)
            if other is not None and other.id != candidate.get("person_id"):
                return False, other.canonical_name
    return False, None


def resolve(session, doc, row, *, editor_period=False):
    if row.status == "confirmed" and (row.evidence or "").startswith(AUTO_CONFIRMED):
        row.status = "proposed"  # the automatic decision is taken again below
    text = doc.text or doc.text_md or ""
    pos = row.chapter_position if editor_period else period_position(text, row.chapter_position)
    periods = session.scalars(select(DocumentTimePeriod).where(
        DocumentTimePeriod.document_id == doc.id, DocumentTimePeriod.position == 0,
        DocumentTimePeriod.confidence != "low")).all()
    period = next((p for p in periods if p.chapter_position == pos), None)
    if period is None:
        period = next((p for p in periods if p.chapter_position is None), None)
    start, end, basis, evidence = time_reference(row.anchor_quote, row.manual_year, doc.published_on, period)
    row.time_basis, row.evidence = basis, evidence
    row.reference_year = start.year if start else None
    row.reference_date = start if basis == "publication_date" else None
    row.person_id = row.person_name = row.wikidata_qid = None
    row.candidates = []
    if start is None or row.office_code in OPTIONAL_COUNTRY:  # functions have no holder lookup
        return None
    try:
        candidates = holders(row.office_code, slug_to_name(row.country_slug) if row.country_slug else None,
                             start, end, publication=basis == "publication_date")
    except OfficeLookupError:
        logger.warning("office holder lookup failed for document %s", doc.id, exc_info=True)
        return LOOKUP_WARNING
    for candidate in candidates:
        candidate["person_id"] = match_person(session, candidate)
    row.candidates = candidates
    if len(candidates) == 1:
        choose_candidate(row, candidates[0])
        if row.status == "proposed":
            named, other = compare_with_text(session, doc, row, candidates[0])
            if named:
                row.status, row.evidence = "confirmed", f"{AUTO_CONFIRMED}; {evidence}"
            elif other:
                warning = f"w tekście stoi {other}, a Wikidata wskazuje: {candidates[0]['name']}"
                row.evidence = f"{evidence}; uwaga: {warning}"
                return warning
    return None


def choose_candidate(row, candidate):
    row.person_name, row.wikidata_qid, row.person_id = candidate["name"], candidate["qid"], candidate.get("person_id")


def create(session, doc, data, *, editor_period=False):
    if set(data) - {"chapter_position", "phrase", "anchor_quote", "office_code", "country_slug"}:
        raise OfficeInputError("fields")
    pos, phrase, code = data.get("chapter_position"), data.get("phrase"), data.get("office_code")
    if type(pos) is not int or pos < 0 or not isinstance(phrase, str) or not phrase.strip() or code not in VOCABULARY:
        raise OfficeInputError("mention")
    text = _editor_chapter(doc, pos)["text"]
    if phrase not in text:
        raise OfficeInputError("phrase")
    country = data.get("country_slug")
    if VOCABULARY[code][1] and (not isinstance(country, str) or not slug_to_name(country)):
        raise OfficeInputError("country")
    if code == "kanclerz" and country not in ("niemcy", "austria"):
        raise OfficeInputError("chancellor")
    if code in OPTIONAL_COUNTRY:
        if country is not None and (not isinstance(country, str) or not slug_to_name(country)):
            raise OfficeInputError("country")
    elif not VOCABULARY[code][1]:
        country = None
    quote = data.get("anchor_quote")
    if quote is None or quote == phrase:
        offset = text.index(phrase)
        quote = sentence_at(text, offset, offset + len(phrase))
    if not isinstance(quote, str) or quote not in text or phrase not in quote:
        raise OfficeInputError("quote")
    digest = mention_hash(phrase, quote)
    existing = session.scalar(select(DocumentOfficeMention).where(
        DocumentOfficeMention.document_id == doc.id, DocumentOfficeMention.chapter_position == pos,
        DocumentOfficeMention.mention_hash == digest))
    if existing:
        return existing, False, None
    row = DocumentOfficeMention(document_id=doc.id, chapter_position=pos, phrase=phrase, anchor_quote=quote,
                                mention_hash=digest, office_code=code, country_slug=country, status="proposed")
    warning = resolve(session, doc, row, editor_period=editor_period)
    session.add(row)
    session.flush()
    return row, True, warning


def detect(session, doc, pos, *, editor_period=False):
    text = _editor_chapter(doc, pos)["text"]
    session.execute(delete(DocumentOfficeMention).where(
        DocumentOfficeMention.document_id == doc.id, DocumentOfficeMention.chapter_position == pos,
        DocumentOfficeMention.status == "proposed"))
    warnings = []
    for mention in detect_mentions(text):
        _, _, warning = create(
            session, doc, {k: v for k, v in dict(mention, chapter_position=pos).items() if k not in ("start", "end")},
            editor_period=editor_period,
        )
        if warning:
            warnings.append(f"{mention['phrase']}: {warning}")
    return warnings


def group_key(row):
    """Identifier shared by proposals that may be reviewed together, else None.

    Only proposals with one resolved person merge: the same office, country, person, chapter and temporal
    evidence. Ambiguous (several candidates) or unresolved mentions always stay separate.
    """
    if row.status != "proposed" or not row.wikidata_qid or len(row.candidates or []) > 1:
        return None
    raw = json.dumps([row.chapter_position, row.office_code, row.country_slug, row.wikidata_qid,
                      row.evidence, row.manual_year])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def decide_many(session, doc, ids, status):
    """Set one review status on several mentions of a document; all or nothing (caller commits)."""
    if status not in ("confirmed", "rejected"):
        raise OfficeInputError("status")
    if (not isinstance(ids, list) or not 0 < len(ids) <= MAX_BULK
            or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids)):
        raise OfficeInputError("ids")
    rows = session.scalars(select(DocumentOfficeMention).where(
        DocumentOfficeMention.document_id == doc.id, DocumentOfficeMention.id.in_(ids))).all()
    if len(rows) != len(ids):
        raise LookupError()
    for row in rows:
        row.status = status
    return rows


def serialize(row, doc=None):
    result = {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name != "mention_hash"}
    for key in ("reference_date", "created_at", "updated_at"):
        result[key] = result[key].isoformat() if result[key] else None
    result.update(office_label=VOCABULARY[row.office_code][0],
                  country_name=slug_to_name(row.country_slug) if row.country_slug else None,
                  group_key=group_key(row))
    if doc is not None:
        try:
            result["reader_chapter_position"] = period_position(doc.text or doc.text_md or "", row.chapter_position) or 1
        except IndexError:
            result["reader_chapter_position"] = None  # Preserved decision after the document was restructured.
    return result
