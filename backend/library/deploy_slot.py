"""NAS test slot isolation (docs/adr/adr-043-nas-test-slots.md).

A slot container runs a branch next to production with the same Vault secrets.
Vault values win over environment variables, so the few settings a slot has to
replace are read from ``LENIE_SLOT_<KEY>`` here. Without ``LENIE_SLOT`` nothing
changes. With it, every missing or contradictory setting is an error: a slot
must never fall back to production values by accident.

- ``LENIE_SLOT``: ``1`` to ``4``.
- ``LENIE_SLOT_DB_MODE``: ``shared`` (production database) or ``own``.
- ``LENIE_SLOT_POSTGRESQL_DATABASE``: required in ``own`` mode only.
- ``LENIE_SLOT_STORAGE_ACCESS_KEY`` / ``..._SECRET_KEY``: the read-only MinIO user.
- ``OPENROUTER_SLOT_API_KEY``: the slots' own OpenRouter key, kept in Vault next
  to the production one.
"""

import os

SLOTS = ("1", "2", "3", "4")
DB_MODES = ("shared", "own")


class SlotConfigError(RuntimeError):
    """A test slot is configured in a way that could reach production data."""


def slot_id() -> str | None:
    """Return the slot number, or None outside a slot (production, local dev)."""
    slot = os.environ.get("LENIE_SLOT", "").strip()
    if not slot:
        stray = sorted(k for k, v in os.environ.items() if k.startswith("LENIE_SLOT_") and v)
        if stray:
            raise SlotConfigError(f"{', '.join(stray)} set without LENIE_SLOT")
        return None
    if slot not in SLOTS:
        raise SlotConfigError(f"LENIE_SLOT must be one of {SLOTS}, got {slot!r}")
    return slot


def db_mode() -> str | None:
    """Return ``shared`` or ``own`` inside a slot, None outside."""
    if slot_id() is None:
        return None
    mode = os.environ.get("LENIE_SLOT_DB_MODE", "").strip()
    if mode not in DB_MODES:
        raise SlotConfigError(f"LENIE_SLOT_DB_MODE must be one of {DB_MODES}, got {mode!r}")
    return mode


def database_name(cfg) -> str:
    """Return the database this process must use."""
    production = cfg.require("POSTGRESQL_DATABASE")
    mode = db_mode()
    if mode is None:
        return production
    override = os.environ.get("LENIE_SLOT_POSTGRESQL_DATABASE", "").strip()
    if mode == "shared":
        if override:
            raise SlotConfigError("LENIE_SLOT_POSTGRESQL_DATABASE is set, but LENIE_SLOT_DB_MODE is 'shared'")
        return production
    if not override or override == production:
        raise SlotConfigError("an own-database slot needs LENIE_SLOT_POSTGRESQL_DATABASE, other than production")
    return override


def storage_credentials(access_key: str | None, secret_key: str | None) -> tuple[str | None, str | None]:
    """Return S3 credentials: the given ones, or the slot's read-only user."""
    if slot_id() is None:
        return access_key, secret_key
    access = os.environ.get("LENIE_SLOT_STORAGE_ACCESS_KEY", "").strip()
    secret = os.environ.get("LENIE_SLOT_STORAGE_SECRET_KEY", "").strip()
    if not access or not secret:
        raise SlotConfigError("a slot needs LENIE_SLOT_STORAGE_ACCESS_KEY and LENIE_SLOT_STORAGE_SECRET_KEY")
    return access, secret


def openrouter_api_key(cfg) -> str | None:
    """Return the OpenRouter key; a slot uses only its own, spend-limited one.

    Without ``OPENROUTER_SLOT_API_KEY`` OpenRouter is not configured in the slot:
    there is deliberately no fallback to the production key.
    """
    name = "OPENROUTER_API_KEY" if slot_id() is None else "OPENROUTER_SLOT_API_KEY"
    return cfg.get(name) or None


def whatsapp_bridge(cfg) -> tuple[str | None, str | None]:
    """Return the bridge URL and token; a slot never drives the real WhatsApp device."""
    if slot_id() is not None:
        return None, None
    return cfg.get("WHATSAPP_BRIDGE_URL"), cfg.get("WHATSAPP_BRIDGE_TOKEN")


def consumes_analysis_queue() -> bool:
    """False in a shared-database slot: the queue there belongs to production."""
    return db_mode() != "shared"


def validate(cfg) -> None:
    """Fail at start-up, not on the first request, when a slot is misconfigured."""
    if slot_id() is None:
        return
    database_name(cfg)
    if (cfg.get("STORAGE_BACKEND") or "local").lower() != "local":
        storage_credentials(None, None)
