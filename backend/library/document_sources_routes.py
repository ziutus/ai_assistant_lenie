"""Flask blueprint: reviewing one information source of a document.

  PATCH /document/<id>/information_sources/<link_id>
        {name?, source_type?, role?, review_status?: approved|needs_review|rejected}
        rename / retype / approve / reject the link; answers the updated entry.
        A rejected link is hidden from GET /document/<id>/information_sources (``?include_rejected=1`` lists it).

Listing and the plain approve live in ``server.py`` (``GET /document/<id>/information_sources``,
``POST .../<link_id>/approve``); the rules are in ``library/document_source_review.py``.
"""

import logging

from flask import Blueprint, jsonify, request

from library.db.engine import get_scoped_session
from library.document_source_review import update_document_source_link
from library.geopolitics_service import GeopoliticsError

logger = logging.getLogger(__name__)

bp = Blueprint("document_sources", __name__)


@bp.route("/document/<int:doc_id>/information_sources/attribution", methods=["POST"])
def document_information_sources_attribution(doc_id: int):
    """Recompute how the text attributes each source (anonymous / official / leaked / unspecified).

    Body ``{model?}``: without it only the rules run (no LLM, free); with it the sentences the rules could not
    decide are asked in one call per source. A value a reviewer set is kept.
    """
    from library.db.models import Document
    from library.document_analysis_service import _extract_text
    from library.information_provenance import apply_source_attribution

    session = get_scoped_session()
    data = request.get_json(silent=True) or {}
    model = data.get("model") if isinstance(data, dict) else None
    if model is not None and not isinstance(model, str):
        return jsonify({"status": "error", "message": "model ma być tekstem"}), 400
    doc = session.get(Document, doc_id)
    if doc is None:
        return jsonify({"status": "error", "message": "Nie znaleziono dokumentu"}), 404
    text, _ = _extract_text(doc, prefer_md=True)
    if not text:
        return jsonify({"status": "error", "message": "Dokument nie ma tekstu"}), 400
    try:
        result = apply_source_attribution(session, doc, text, model or None)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("source attribution of document %s failed", doc_id)
        return jsonify({"status": "error", "message": "Nie udało się ocenić źródeł"}), 500
    return jsonify({"status": "success", **result}), 200


@bp.route("/document/<int:doc_id>/information_sources/<int:link_id>", methods=["PATCH"])
def document_information_source_update(doc_id: int, link_id: int):
    session = get_scoped_session()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"status": "error", "message": "Wymagany obiekt JSON"}), 400
    try:
        entry = update_document_source_link(session, doc_id, link_id, data)
        session.commit()
    except GeopoliticsError as exc:
        session.rollback()
        return jsonify({"status": "error", "message": exc.message}), exc.status
    except Exception:
        session.rollback()
        logger.exception("information source link %s of document %s update failed", link_id, doc_id)
        return jsonify({"status": "error", "message": "Błąd zapisu źródła"}), 500
    return jsonify({"status": "success", "entry": entry}), 200
