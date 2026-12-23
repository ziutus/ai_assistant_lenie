"""REST for the dictionary of organization types (``organization_types``).

  GET    /organization_types                  — every type with ``organization_count`` plus ``untyped_count``
  POST   /organization_types                  — {code, label, sort_order?, description?}: add a type (no deploy)
  PATCH  /organization_types/<code>           — {label?, sort_order?, description?}; the code never changes
  DELETE /organization_types/<code>           — only a type no organization uses (409 + count otherwise)
  POST   /organization_types/<code>/merge     — {target}: move every organization to another type, then delete this one

Standard application authentication applies (a ``read_only`` key cannot write). The ``country`` type carries the
``kraj-*`` identity of a state (see ``organization_registry``), so it can be neither deleted nor merged.
"""

import logging

from flask import Blueprint, jsonify, request
from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from library.db.engine import get_scoped_session
from library.db.models import Organization, OrganizationType
from library.organization_type_store import (
    COUNTRY_TYPE,
    bust_cache,
    check_new_type,
    check_type_changes,
    list_types,
)

organization_types_bp = Blueprint("organization_types", __name__)
logger = logging.getLogger(__name__)


def _error(message, status):
    return jsonify({"status": "error", "message": message}), status


def _counts(session):
    return dict(session.execute(
        select(Organization.organization_type, func.count()).where(Organization.organization_type.is_not(None))
        .group_by(Organization.organization_type)
    ).all())


def _item(entry, counts):
    return {
        "code": entry.code, "label": entry.label, "description": entry.description,
        "sort_order": entry.sort_order, "organization_count": counts.get(entry.code, 0),
    }


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


@organization_types_bp.route("/organization_types", methods=["GET", "POST", "OPTIONS"])
def organization_types_collection():
    if request.method == "OPTIONS":
        return {"status": "OK"}, 200
    session = get_scoped_session()
    if request.method == "GET":
        counts = _counts(session)
        untyped = session.scalar(
            select(func.count()).select_from(Organization).where(Organization.organization_type.is_(None))
        )
        return jsonify({
            "status": "success",
            "types": [_item(entry, counts) for entry in list_types(session)],
            "untyped_count": untyped or 0,
        })
    data = _body()
    if data is None:
        return _error("Wymagany obiekt JSON", 400)
    values, problem = check_new_type(
        code=data.get("code"), label=data.get("label"),
        sort_order=data.get("sort_order", 100), description=data.get("description"),
    )
    if problem:
        return _error(problem, 400)
    if session.get(OrganizationType, values["code"]) is not None:
        return _error("Typ o tym kodzie już istnieje", 409)
    try:
        session.add(OrganizationType(**values))
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("organization type create failed")
        return _error("Nie udało się zapisać typu organizacji", 500)
    bust_cache()
    return jsonify({"status": "success", "type": {**values, "organization_count": 0}}), 201


@organization_types_bp.route("/organization_types/<code>", methods=["PATCH", "DELETE", "OPTIONS"])
def organization_type_item(code):
    if request.method == "OPTIONS":
        return {"status": "OK"}, 200
    session = get_scoped_session()
    row = session.get(OrganizationType, code)
    if row is None:
        return _error("Nie znaleziono typu organizacji", 404)
    used = session.scalar(
        select(func.count()).select_from(Organization).where(Organization.organization_type == code)
    ) or 0
    if request.method == "PATCH":
        data = _body()
        if data is None:
            return _error("Wymagany obiekt JSON", 400)
        changes, problem = check_type_changes(data)
        if problem:
            return _error(problem, 400)
        for field, value in changes.items():
            setattr(row, field, value)
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("organization type update failed")
            return _error("Nie udało się zapisać typu organizacji", 500)
        bust_cache()
        return jsonify({"status": "success", "type": {
            "code": row.code, "label": row.label, "description": row.description,
            "sort_order": row.sort_order, "organization_count": used,
        }})
    if code == COUNTRY_TYPE:
        return _error("Typ „country” jest używany przez kraje i nie można go usunąć", 409)
    if used:
        return jsonify({
            "status": "error", "organization_count": used,
            "message": f"Typ jest przypisany do {used} organizacji. Scal go z innym typem albo zmień ich typ.",
        }), 409
    try:
        session.delete(row)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("organization type delete failed")
        return _error("Nie udało się usunąć typu organizacji", 500)
    bust_cache()
    return jsonify({"status": "success", "deleted": code})


@organization_types_bp.route("/organization_types/<code>/merge", methods=["POST", "OPTIONS"])
def organization_type_merge(code):
    """Move every organization of ``code`` to ``target`` and delete ``code`` (clean-up of a duplicate spelling)."""
    if request.method == "OPTIONS":
        return {"status": "OK"}, 200
    data = _body()
    target = data.get("target") if data else None
    if not isinstance(target, str) or not target:
        return _error("Podaj kod typu docelowego (target)", 400)
    if target == code:
        return _error("Typ docelowy musi być inny niż źródłowy", 400)
    if COUNTRY_TYPE in (code, target):
        return _error("Typ „country” nie bierze udziału w scalaniu", 400)
    session = get_scoped_session()
    if session.get(OrganizationType, code) is None:
        return _error("Nie znaleziono typu organizacji", 404)
    if session.get(OrganizationType, target) is None:
        return _error("Nie znaleziono typu docelowego", 404)
    try:
        organizations = session.scalars(
            select(Organization).where(Organization.organization_type == code)
            .options(load_only(Organization.organization_type, Organization.review_prompt_versions))
            .with_for_update()
        ).all()
        for organization in organizations:
            organization.organization_type = target
        moved = len(organizations)
        session.flush()
        session.delete(session.get(OrganizationType, code))
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("organization type merge failed")
        return _error("Nie udało się scalić typów organizacji", 500)
    bust_cache()
    return jsonify({"status": "success", "merged": code, "target": target, "moved": moved})
