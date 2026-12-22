"""Manage the shared control-question bank."""

from datetime import datetime, timezone

from flask import Blueprint, abort, g, jsonify, request
from sqlalchemy import func, select

from library.control_question_store import lock_question_bank
from library.control_question_tags import TAG_TO_HEADERS
from library.db.engine import get_scoped_session
from library.db.models import ControlQuestion

bp = Blueprint("control_questions", __name__)


@bp.before_request
def _require_api_key():
    if request.method != "OPTIONS" and (getattr(g, "auth", None) is None or g.auth.kind not in {"user", "service"}):
        abort(403, "Wymagany jest klucz API użytkownika lub klucz serwisowy.")

@bp.errorhandler(400)
@bp.errorhandler(403)
@bp.errorhandler(404)
def _client_error(error):
    return jsonify(status="error", message=error.description), error.code


def _tags(row: ControlQuestion) -> list[str]:
    return [tag.strip().lower() for tag in (row.tags or "").split(",") if tag.strip()]


def _serialize(row: ControlQuestion) -> dict:
    return {
        "id": row.id,
        "source_file": row.source_file,
        "section_header": row.section_header,
        "body": row.body,
        "tags": _tags(row),
        "position": row.position,
        "active": row.active,
        "updated_at": row.updated_at.isoformat(),
    }


def _values(*, creating: bool = False) -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, "Prześlij dane pytania jako obiekt JSON.")
    if data.keys() - {"section_header", "body", "tags", "source_file", "active"}:
        abort(400, "Przesłano nieznane pole pytania.")

    values = {}
    if creating or "section_header" in data:
        header = data.get("section_header")
        if not isinstance(header, str) or not header.strip() or len(header) > 2000:
            abort(400, "Podaj treść pytania o długości do 2000 znaków.")
        values["section_header"] = header.strip()
    if "body" in data:
        if data["body"] is not None and not isinstance(data["body"], str):
            abort(400, "Opis pytania musi być tekstem lub mieć wartość pustą.")
        values["body"] = data["body"]
    if "tags" in data:
        tags = data["tags"]
        if not isinstance(tags, list) or any(
            not isinstance(tag, str) or not tag.strip() or "," in tag for tag in tags
        ):
            abort(400, "Podaj tagi jako listę niepustych tekstów bez przecinków.")
        joined = ",".join(tag.strip().lower() for tag in tags)
        if len(joined) > 255:
            abort(400, "Tagi po połączeniu mogą mieć najwyżej 255 znaków.")
        values["tags"] = joined or None
    if creating or "source_file" in data:
        source = data.get("source_file", "lenie")
        if not isinstance(source, str) or not source.strip() or len(source) > 255:
            abort(400, "Podaj kategorię o długości do 255 znaków.")
        values["source_file"] = source.strip()
    if "active" in data:
        if not isinstance(data["active"], bool):
            abort(400, "Pole aktywności musi mieć wartość logiczną.")
        values["active"] = data["active"]
    return values


def _next_position(session, source_file: str) -> int:
    maximum = session.scalar(
        select(func.max(ControlQuestion.position)).where(ControlQuestion.source_file == source_file),
    )
    return (maximum if maximum is not None else -1) + 1


@bp.get("/control_questions")
def list_control_questions():
    session = get_scoped_session()
    rows = session.scalars(
        select(ControlQuestion).order_by(ControlQuestion.source_file, ControlQuestion.position, ControlQuestion.id),
    )
    questions = [_serialize(row) for row in rows]
    tags = set(TAG_TO_HEADERS)
    for question in questions:
        tags.update(question["tags"])
    return jsonify(status="success", questions=questions, tags=sorted(tags))


@bp.post("/control_questions")
def create_control_question():
    values = _values(creating=True)
    session = get_scoped_session()
    lock_question_bank(session)
    row = ControlQuestion(position=_next_position(session, values["source_file"]), **values)
    session.add(row)
    session.flush()
    question = _serialize(row)
    session.commit()
    return jsonify(status="success", question=question), 201


@bp.patch("/control_questions/<int:question_id>")
def update_control_question(question_id: int):
    values = _values()
    session = get_scoped_session()
    lock_question_bank(session)
    row = session.get(ControlQuestion, question_id)
    if row is None:
        abort(404, "Nie znaleziono pytania kontrolnego.")
    if "source_file" in values and values["source_file"] != row.source_file:
        row.position = _next_position(session, values["source_file"])
    for field, value in values.items():
        setattr(row, field, value)
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    question = _serialize(row)
    session.commit()
    return jsonify(status="success", question=question)
