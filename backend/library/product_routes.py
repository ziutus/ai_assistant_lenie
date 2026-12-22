"""Flask routes for the product registry and document-backed product views."""

import logging

from flask import Blueprint, g, jsonify, request
from sqlalchemy import func, select
from werkzeug.exceptions import HTTPException

from library import product_service as service
from library.db.engine import get_scoped_session
from library.db.models import Document

bp = Blueprint("products", __name__)
logger = logging.getLogger(__name__)


@bp.errorhandler(service.ProductError)
def _product_error(exc):
    return jsonify(status="error", message=str(exc)), exc.status


@bp.errorhandler(Exception)
def _unexpected_error(exc):
    if isinstance(exc, HTTPException):
        return exc
    logger.exception("Product request failed")
    return jsonify(status="error", message="Nie udało się wykonać operacji na produktach."), 500


def _body():
    data = request.get_json(silent=True) if request.data else {}
    if not isinstance(data, dict):
        raise service.ProductError("Oczekiwano obiektu JSON.")
    return data


def _user_id():
    return getattr(getattr(g, "auth", None), "user_id", None)


def _page_params():
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 200)
        offset = max(int(request.args.get("offset", 0)), 0)
    except ValueError as exc:
        raise service.ProductError("limit i offset muszą być liczbami.") from exc
    return (request.args.get("q") or "").strip().casefold(), limit, offset


@bp.get("/products")
def list_products():
    q, limit, offset = _page_params()
    items, total = service.list_registry(get_scoped_session(), q, limit, offset)
    return jsonify(status="success", products=items, total=total, limit=limit, offset=offset)


@bp.post("/products")
def create_product():
    data = _body()
    session = get_scoped_session()
    product, created = service.create_product(
        session, name=data.get("name"), description=data.get("description"),
        aliases=data.get("aliases"), parent_id=data.get("parent_id"), user_id=_user_id(),
    )
    item = service.product_data(product, service.load_products(session))
    session.commit()
    return jsonify(status="success", product=item, created=created), 201 if created else 200


@bp.get("/products/<int:product_id>")
def get_product(product_id):
    products = service.load_products(get_scoped_session())
    return jsonify(status="success", product=service.product_data(service.require_product(products, product_id),
                                                                  products))


@bp.patch("/products/<int:product_id>")
def update_product(product_id):
    session = get_scoped_session()
    product = service.update_product(session, product_id, _body())
    item = service.product_data(product, service.load_products(session))
    session.commit()
    return jsonify(status="success", product=item)


@bp.delete("/products/<int:product_id>")
def delete_product(product_id):
    session = get_scoped_session()
    service.delete_product(session, product_id)
    session.commit()
    return jsonify(status="success")


@bp.delete("/products/<int:product_id>/aliases/<int:alias_id>")
def delete_alias(product_id, alias_id):
    session = get_scoped_session()
    service.delete_alias(session, product_id, alias_id)
    session.commit()
    return jsonify(status="success")


@bp.get("/entity_products")
def entity_products_list():
    q, limit, offset = _page_params()
    page, total = service.ProductViews(get_scoped_session()).index(q, limit, offset)
    return jsonify(status="success", total=total, limit=limit, offset=offset, products=page)


@bp.get("/entity_product")
def entity_product_detail():
    name = (request.args.get("name") or "").strip()
    if not name:
        raise service.ProductError("Brakuje parametru name.")
    return jsonify(status="success", **service.ProductViews(get_scoped_session()).detail(name))


@bp.put("/entity_product/description")
def entity_product_set_description():
    data = _body()
    name, description = data.get("name"), data.get("description")
    if not isinstance(name, str) or not name.strip() or not isinstance(description, str) or len(description) > 2000:
        raise service.ProductError("Nieprawidłowa nazwa lub opis.")
    session = get_scoped_session()
    result = service.set_description(session, name, description, _user_id())
    session.commit()
    return jsonify(status="success", **result)


@bp.post("/document/<int:document_id>/products/apply_registry")
def apply_registry(document_id):
    from library.document_busy import DocumentBusy, busy_response, claim_document
    from library.document_editing import document_has_embeddings
    from library.entity_text import document_ner_text
    from library.product_detection import apply_product_plan, plan_product_mentions

    dry_run = _body().get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise service.ProductError("dry_run musi być wartością logiczną.")
    session = get_scoped_session()
    try:
        with claim_document(document_id, "wykrywanie produktów z rejestru"):
            if session.get_bind().dialect.name == "postgresql" and not session.scalar(
                select(func.pg_try_advisory_xact_lock(22_004, document_id))
            ):
                raise DocumentBusy("wykrywanie encji lub produktów")
            doc = session.get(Document, document_id)
            if doc is None:
                raise service.ProductError("Nie znaleziono dokumentu.", 404)
            if not dry_run and document_has_embeddings(session, document_id):
                raise service.ProductError("Otwórz dokument do edycji przed zmianą encji.", 409)
            plan = plan_product_mentions(session, doc, document_ner_text(doc))
            changes = plan.summary()
            if not dry_run:
                apply_product_plan(session, doc, plan)
                session.commit()
    except DocumentBusy as busy:
        return busy_response(busy)
    return jsonify(status="success", dry_run=dry_run, **changes)
