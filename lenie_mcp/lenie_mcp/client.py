"""Thin REST client for the Lenie backend. Never exposes the API key in errors."""

from __future__ import annotations

import httpx

from .config import Settings


class LenieError(RuntimeError):
    """Short, key-free error message safe to return to the model."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class LenieClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self._api_key = settings.api_key
        self._http = httpx.Client(
            base_url=settings.api_url,
            headers={"x-api-key": settings.api_key},
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )

    def _request(self, method: str, path: str, **kwargs):
        try:
            resp = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise LenieError(f"Lenie API unreachable: {type(exc).__name__}") from None
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                if isinstance(body, dict):
                    message = body.get("message") or body.get("description")
                    if isinstance(message, str):
                        detail = self._redact(message)[:200]
            except ValueError:
                pass
            raise LenieError(f"Lenie API {method} {path} -> HTTP {resp.status_code} {detail}".strip(), resp.status_code)
        try:
            return resp.json()
        except ValueError:
            raise LenieError(f"Lenie API {method} {path} returned non-JSON") from None

    def get(self, endpoint: str, /, **params):
        return self._request("GET", endpoint, params={k: v for k, v in params.items() if v is not None})

    def post(self, path: str, payload: dict):
        return self._request("POST", path, json=payload)

    def patch(self, path: str, payload: dict):
        return self._request("PATCH", path, json=payload)

    def delete(self, path: str):
        return self._request("DELETE", path)

    def redact_data(self, data):
        """Remove a reflected credential before returning backend data to a model."""
        if isinstance(data, str):
            return self._redact(data)
        if isinstance(data, list):
            return [self.redact_data(item) for item in data]
        if isinstance(data, dict):
            return {key: self.redact_data(value) for key, value in data.items()}
        return data

    def _redact(self, value: str) -> str:
        return value.replace(self._api_key, "[redacted]") if self._api_key else value

    def company_registry_check(self, nip: str | None = None, krs: str | None = None, organization_id: int | None = None):
        if sum(v is not None for v in (nip, krs, organization_id)) != 1:
            raise ValueError("Provide exactly one of nip, krs, organization_id")
        return self._request("GET", "/company_registry/check",
                             params={k: v for k, v in {"nip": nip, "krs": krs, "organization_id": organization_id}.items() if v is not None},
                             timeout=httpx.Timeout(180.0, connect=10.0))
