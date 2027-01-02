"""``/cloud_costs/<cloud>``: what the cloud account costs, one endpoint per cloud (see ``gcp_billing.py``)."""

import re

from flask import Blueprint, abort, g, jsonify, request

from library import gcp_billing
from library.config_loader import load_config

bp = Blueprint("cloud_costs", __name__)


@bp.get("/cloud_costs/gcp")
def gcp_costs():
    """Google Cloud costs of one invoice month (``?month=YYYY-MM``, default: the previous one), in the
    billing currency. Billing data is for the household's own keys, not for read-only ones."""
    if getattr(g, "auth", None) is None or g.auth.kind not in {"user", "service"}:
        abort(403, "user or service API key required")
    value = request.args.get("month")
    if value and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        return jsonify({"status": "error", "message": "month must be YYYY-MM"}), 400
    month = value.replace("-", "") if value else gcp_billing.shift_month(gcp_billing.current_month(), -1)
    cfg = load_config()
    return jsonify(gcp_billing.report(
        month, cfg.get(gcp_billing.CREDENTIALS_KEY), cfg.get(gcp_billing.TABLE_KEY),
    ))
