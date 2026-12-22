"""Office review API, protected by the application's global authentication."""
import logging

from flask import Blueprint, jsonify, request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException

from library import office_mentions_service as service
from library.analysis_progress import record_offices_check
from library.db.engine import get_scoped_session
from library.db.models import Document, DocumentOfficeMention, Person
from library.office_vocabulary import VOCABULARY
from library.person_life_dates import fill_life_dates
from library.wikidata_life_dates import life_dates_for_qid

bp = Blueprint("office_mentions", __name__)
logger = logging.getLogger(__name__)


@bp.errorhandler(Exception)
def failure(exc):
    get_scoped_session().rollback()
    if isinstance(exc, IntegrityError):
        return jsonify(status="error", message="Stanowisko lub osoba już istnieje"), 409
    if isinstance(exc, service.OfficeInputError):
        return jsonify(status="error", message=service.INPUT_MESSAGES.get(exc.code, "Nieprawidłowe żądanie")), 400
    if isinstance(exc, (ValueError, HTTPException)):
        logger.info("office mention request refused", exc_info=True)
        return jsonify(status="error", message="Nieprawidłowe żądanie lub brak rozdziału"), 400
    if isinstance(exc, LookupError):
        return jsonify(status="error", message="Nie znaleziono rekordu"), 404
    logger.exception("Office mention request failed")
    return jsonify(status="error", message="Nie udało się zapisać stanowiska"), 500


def require(model, identifier):
    row = get_scoped_session().get(model, identifier)
    if row is None:
        raise LookupError()
    return row


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise service.OfficeInputError("json")
    return data


def items(doc_id, chapter=None):
    query = select(DocumentOfficeMention).where(DocumentOfficeMention.document_id == doc_id)
    if chapter is not None:
        query = query.where(DocumentOfficeMention.chapter_position == chapter)
    doc = require(Document, doc_id)
    return [service.serialize(r, doc) for r in get_scoped_session().scalars(query.order_by(DocumentOfficeMention.id))]


@bp.get("/office_vocabulary")
def vocabulary():
    return jsonify([dict(code=k, label=v[0], needs_country=v[1]) for k, v in VOCABULARY.items()])


@bp.get("/document/<int:doc_id>/offices")
def listing(doc_id):
    require(Document, doc_id)
    chapter = request.args.get("chapter")
    if chapter is not None and (not chapter.isdigit()):
        raise service.OfficeInputError("chapter")
    return jsonify(status="success", items=items(doc_id, int(chapter) if chapter is not None else None))


@bp.post("/document/<int:doc_id>/chapter/<int:pos>/offices/detect")
def detect(doc_id, pos):
    session = get_scoped_session()
    doc = require(Document, doc_id)
    warnings = service.detect(session, doc, pos)
    record_offices_check(doc, pos)
    session.commit()
    return jsonify(status="success", items=items(doc_id, pos), warnings=warnings)


@bp.post("/document/<int:doc_id>/offices")
def create(doc_id):
    session = get_scoped_session()
    row, created, warning = service.create(session, require(Document, doc_id), body())
    if not created:
        return jsonify(status="error", message="Stanowisko już istnieje"), 409
    session.commit()
    return jsonify(status="success", item=service.serialize(row), warnings=[warning] if warning else []), 201


@bp.post("/document/<int:doc_id>/offices/decide")
def decide(doc_id):
    """Confirm or reject several mentions at once: ``{"ids": [1, 2], "status": "confirmed"}``."""
    session = get_scoped_session()
    data = body()
    if set(data) != {"ids", "status"}:
        raise service.OfficeInputError("fields")
    rows = service.decide_many(session, require(Document, doc_id), data["ids"], data["status"])
    session.commit()
    return jsonify(status="success", items=[service.serialize(r) for r in rows])


@bp.patch("/office_mentions/<int:identifier>")
def patch(identifier):
    row, data = require(DocumentOfficeMention, identifier), body()
    if not data or set(data) - {"status", "manual_year", "person_id", "candidate_qid"}:
        raise service.OfficeInputError("fields")
    if "candidate_qid" in data and "person_id" in data:
        raise service.OfficeInputError("one_person")
    session = get_scoped_session()
    warning = None
    if "manual_year" in data:
        row.manual_year = data["manual_year"]
        warning = service.resolve(session, require(Document, row.document_id), row)
    if "candidate_qid" in data:
        candidate = next((c for c in row.candidates if c["qid"] == data["candidate_qid"]), None)
        if candidate is None:
            raise service.OfficeInputError("candidate")
        service.choose_candidate(row, candidate)
    if "person_id" in data:
        if type(data["person_id"]) is not int:
            raise service.OfficeInputError("person")
        person = require(Person, data["person_id"])
        row.person_id, row.person_name, row.wikidata_qid = person.id, person.canonical_name, person.wikidata_qid
    if "status" in data:
        if data["status"] not in ("proposed", "confirmed", "rejected"):
            raise service.OfficeInputError("status")
        row.status = data["status"]
    session.commit()
    return jsonify(status="success", item=service.serialize(row), warnings=[warning] if warning else [])


@bp.delete("/office_mentions/<int:identifier>")
def delete(identifier):
    session = get_scoped_session()
    session.delete(require(DocumentOfficeMention, identifier))
    session.commit()
    return jsonify(status="success")


@bp.post("/office_mentions/<int:identifier>/add_person")
def add_person(identifier):
    session = get_scoped_session()
    row = require(DocumentOfficeMention, identifier)
    if not row.person_name or not row.wikidata_qid:
        raise service.OfficeInputError("no_person")
    person = session.scalar(select(Person).where(Person.wikidata_qid == row.wikidata_qid))
    if person is None:
        existing = service.match_person(session, {"qid": row.wikidata_qid, "name": row.person_name})
        person = session.get(Person, existing) if existing else None
    if person is None:
        person = Person(canonical_name=row.person_name, wikidata_qid=row.wikidata_qid)
        if row.wikidata_qid:
            fill_life_dates(person, life_dates_for_qid(row.wikidata_qid))
        session.add(person)
        session.flush()
    row.person_id = person.id
    session.commit()
    return jsonify(status="success", item=service.serialize(row))
