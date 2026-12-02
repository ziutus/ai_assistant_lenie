"""Organization types live in the ``organization_types`` table; this module reads and validates them.

``organizations.organization_type`` holds the ``code`` of a row of this dictionary (a nullable foreign key), so the
registry no longer collects free-text spellings such as ``military`` next to ``siły zbrojne``. The table is the single
source of truth for the picker (``GET /organization_types``) and for validation of ``POST``/``PATCH /organizations``.
``SEED_TYPES`` is the data the migration inserted and an OFFLINE fallback for the moment the database cannot be
reached; it is never consulted while the table can be read, so a type added with ``POST /organization_types`` needs no
deploy. Reads without a session go through a process-local cache (60 s); a read with an explicit session bypasses it,
so uncommitted data cannot leak into the cache.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)
TTL_SECONDS = 60

#: A state: its row carries a ``kraj-*`` identity and may not be merged away or deleted (see organization_registry).
COUNTRY_TYPE = "country"
#: Where the migration puts an organization whose old free-text type cannot be told apart.
FALLBACK_TYPE = "other"
CODE_PATTERN = re.compile(r"[a-z][a-z0-9_]{1,29}")
LABEL_MAX = 80
DESCRIPTION_MAX = 300


@dataclass(frozen=True)
class TypeEntry:
    code: str
    label: str
    sort_order: int = 100
    description: str | None = None


SEED_TYPES = (
    TypeEntry("country", "Państwo", 10, "Byt reprezentujący państwo; niesie tożsamość kraj-*."),
    TypeEntry("state_body", "Instytucja państwowa", 20, "Ministerstwa, urzędy, agencje rządowe."),
    TypeEntry("international_org", "Organizacja międzynarodowa", 25, "NATO, ONZ, UE i podobne."),
    TypeEntry("armed_forces", "Siły zbrojne", 30, "Armie i rodzaje sił zbrojnych państwa."),
    TypeEntry("military_unit", "Jednostka wojskowa", 35, "Konkretny związek, pułk, brygada, dywizja."),
    TypeEntry("special_unit", "Jednostka specjalna", 36, "Wojska specjalne i podobne, np. SSO, Prymary."),
    TypeEntry("intelligence_service", "Służba specjalna / wywiad", 37, "Wywiad, kontrwywiad, służby bezpieczeństwa."),
    TypeEntry(
        "composite_formation", "Formacja zbiorcza", 38,
        "Termin zbiorczy grupujący kilka jednostek, np. „ukraińskie siły specjalne”.",
    ),
    TypeEntry("paramilitary", "Formacja paramilitarna / milicja", 40, "Milicje i formacje poza regularną armią."),
    TypeEntry("private_military", "Prywatna firma wojskowa", 45, "Najemnicy działający jako firma."),
    TypeEntry("political", "Partia / ruch / blok polityczny", 50, "Partie, ruchy i bloki polityczne."),
    TypeEntry("company", "Firma", 60, "Przedsiębiorstwa i spółki."),
    TypeEntry("media", "Media", 70, "Redakcje, stacje, portale, agencje prasowe."),
    TypeEntry("ngo", "Organizacja pozarządowa", 80, "Fundacje, stowarzyszenia, organizacje non-profit."),
    TypeEntry("research", "Instytut badawczy / uczelnia", 90, "Instytuty, think tanki, uczelnie."),
    TypeEntry("other", "Inne", 9999, None),
)
_lock = threading.RLock()
_types = SEED_TYPES
_expires_at = 0.0


def _fetch_rows(session=None):
    from sqlalchemy import select

    from library.db.engine import get_session
    from library.db.models import OrganizationType

    own_session = session is None
    if own_session:
        session = get_session()
    try:
        return tuple(
            TypeEntry(row.code, row.label, row.sort_order, row.description)
            for row in session.scalars(
                select(OrganizationType).order_by(OrganizationType.sort_order, OrganizationType.code)
            )
        )
    finally:
        if own_session:
            session.close()


def list_types(session=None):
    """All types ordered by ``sort_order``; falls back to the seed when the table cannot be read."""
    global _types, _expires_at
    with _lock:
        if session is not None:
            try:
                return _fetch_rows(session) or SEED_TYPES
            except (Exception, SystemExit):
                logger.warning("Cannot load organization_types; using seed", exc_info=True)
                return SEED_TYPES
        if time.monotonic() >= _expires_at:
            try:
                _types = _fetch_rows() or SEED_TYPES
            except (Exception, SystemExit):
                logger.warning("Cannot load organization_types; using seed", exc_info=True)
                _types = SEED_TYPES
            _expires_at = time.monotonic() + TTL_SECONDS
        return _types


def type_codes(session=None):
    return tuple(entry.code for entry in list_types(session))


def bust_cache():
    global _expires_at
    with _lock:
        _expires_at = 0.0


def check_organization_type(value, session=None):
    """Validate the ``organization_type`` of an organization write; returns ``(code_or_None, None)`` or ``(None, msg)``.

    Blank means "no type". Anything else must be a code of the dictionary (exactly, case-sensitive: the picker sends
    codes), so a typo is a 400 instead of a new spelling in the registry.
    """
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, "Typ organizacji musi być tekstem (kodem ze słownika typów)"
    value = value.strip()
    if not value:
        return None, None
    if value not in type_codes(session):
        return None, (
            f"Nieznany typ organizacji „{value}”. Wybierz kod ze słownika (GET /organization_types) "
            "albo dodaj nowy typ (POST /organization_types)."
        )
    return value, None


def _clean_label(label):
    if not isinstance(label, str):
        return None
    label = " ".join(label.split())
    return label if 1 <= len(label) <= LABEL_MAX else None


def _clean_sort_order(sort_order):
    return sort_order if type(sort_order) is int and 0 <= sort_order <= 10000 else None


def _clean_description(description):
    """``(value, ok)``: ``None``/blank clears the description."""
    if description is None:
        return None, True
    if not isinstance(description, str):
        return None, False
    description = " ".join(description.split())
    if len(description) > DESCRIPTION_MAX:
        return None, False
    return description or None, True


def check_new_type(*, code, label, sort_order=100, description=None):
    """Validate a new type; returns ``(values, None)`` or ``(None, message)``."""
    if not isinstance(code, str) or CODE_PATTERN.fullmatch(code) is None:
        return None, "Kod musi mieć 2–30 znaków: małe litery, cyfry i podkreślenia, zaczynając od litery"
    clean_label = _clean_label(label)
    if clean_label is None:
        return None, f"Etykieta musi mieć od 1 do {LABEL_MAX} znaków"
    clean_order = _clean_sort_order(sort_order)
    if clean_order is None:
        return None, "Kolejność musi być liczbą całkowitą od 0 do 10000"
    clean_description, ok = _clean_description(description)
    if not ok:
        return None, f"Opis może mieć najwyżej {DESCRIPTION_MAX} znaków"
    return dict(code=code, label=clean_label, sort_order=clean_order, description=clean_description), None


def check_type_changes(data):
    """Validate a ``PATCH`` body (the code never changes); returns ``(changes, None)`` or ``(None, message)``."""
    changes = {}
    if "label" in data:
        label = _clean_label(data["label"])
        if label is None:
            return None, f"Etykieta musi mieć od 1 do {LABEL_MAX} znaków"
        changes["label"] = label
    if "sort_order" in data:
        order = _clean_sort_order(data["sort_order"])
        if order is None:
            return None, "Kolejność musi być liczbą całkowitą od 0 do 10000"
        changes["sort_order"] = order
    if "description" in data:
        description, ok = _clean_description(data["description"])
        if not ok:
            return None, f"Opis może mieć najwyżej {DESCRIPTION_MAX} znaków"
        changes["description"] = description
    if not changes:
        return None, "Podaj label, sort_order lub description"
    return changes, None
