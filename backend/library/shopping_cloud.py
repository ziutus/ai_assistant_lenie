"""The week's shopping list copied to Firestore, for the phone page (web_shopping/).

The NAS writes ``data`` (the computed list, as JSON text); the phone writes only ``changes``
(``{product: {checked, own, removed}}``). One synchronisation takes the changes over and writes a fresh
list, on the condition that the document did not move in between.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Callable

from library.gcp_ingest_pull_service import _service_account_info, _value

CREDENTIALS_KEY = "SHOPPING_CLOUD_SERVICE_ACCOUNT_KEY"
# Fixed by infra/gcloud/shopping.
DATABASE = "shopping"
SCOPES = ("https://www.googleapis.com/auth/datastore",)
TIMEOUT_SECONDS = 30
ATTEMPTS = 3


class ShoppingCloudError(RuntimeError):
    pass


def _number(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def amount_text(item: dict) -> str:
    """The same wording as ``amountText`` of the web interface."""
    parts = []
    if item["grams"]:
        about = ", ".join(f"{_number(p['quantity'])} {p['unit']}" for p in item["pieces"])
        parts.append(f"{_number(item['grams'])} g" + (f" (ok. {about})" if about else ""))
    if item["ml"]:
        parts.append(f"{_number(item['ml'])} ml")
    parts += [f"{_number(u['quantity'])} {u['unit']}" for u in item["units"]]
    if item["unquantified"]:
        parts.append("trochę" if parts else "do smaku")
    return " + ".join(parts) + (" (opcjonalnie)" if item["optional"] else "")


def snapshot(payload: dict) -> dict:
    """What the phone shows, from the answer of ``GET /shopping_list``."""
    return {
        "items": [{"name": i["name"], "category": i["category"], "text": amount_text(i), "checked": i["checked"]}
                  for i in payload["items"]],
        "own_items": payload["own_items"],
    }


def _session(info: dict):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    return AuthorizedSession(service_account.Credentials.from_service_account_info(info, scopes=SCOPES))


def sync(week: str, raw_key: str, apply_changes: Callable[[dict], None], build: Callable[[], dict],
         http: Any = None) -> int:
    """Take the phone's changes over (``apply_changes``), send the list (``build``); returns how many changed."""
    info = _service_account_info(raw_key, CREDENTIALS_KEY)
    http = http or _session(info)
    url = (f"https://firestore.googleapis.com/v1/projects/{info['project_id']}/databases/{DATABASE}"
           f"/documents/lists/{week}")
    taken: set[str] = set()
    for _ in range(ATTEMPTS):
        response = http.get(url, timeout=TIMEOUT_SECONDS)
        if response.status_code == 404:
            params = {"currentDocument.exists": "false"}
        else:
            response.raise_for_status()
            current = response.json()
            params = {"currentDocument.updateTime": current["updateTime"]}
            field = current.get("fields", {}).get("changes")
            changes = _value(field) if field else {}
            apply_changes(changes)
            taken.update(changes)
        fields = {
            "data": {"stringValue": json.dumps(snapshot(build()), ensure_ascii=False)},
            "sent_at": {"stringValue": datetime.datetime.now(datetime.timezone.utc).isoformat()},
            "changes": {"mapValue": {}},
        }
        response = http.patch(url, params=params, json={"fields": fields}, timeout=TIMEOUT_SECONDS)
        if response.status_code == 409 or (response.status_code == 400 and "FAILED_PRECONDITION" in response.text):
            continue  # the phone wrote in between: read again
        response.raise_for_status()
        return len(taken)
    raise ShoppingCloudError("Lista zmieniała się na telefonie w trakcie wysyłania, spróbuj ponownie")
