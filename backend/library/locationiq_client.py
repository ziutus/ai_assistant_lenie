"""LocationIQ geocoding client with match-quality checking (NER stage 3).

Verifies that a name detected by NER is a real geographic place. A bare
geocoder hit is NOT proof: rare Polish exonyms fuzzy-match to wrong places
(live test 2026-07-09: "Cieśnina Ormuz" returned "Płytka Cieśnina" near Iława),
so every hit goes through is_plausible_match() before it counts as resolved.

Free tier limits: 5000 req/day, 2 req/s — callers cache results in
geocode_cache (library/place_verification.py) and this module sleeps between
consecutive requests. API key from config (LOCATIONIQ_API_KEY, in Vault).
"""

import logging
import time
import unicodedata
from difflib import SequenceMatcher

from unidecode import unidecode

import requests

logger = logging.getLogger(__name__)

SEARCH_URL = "https://us1.locationiq.com/v1/search"
REQUEST_TIMEOUT_S = 15

# Free tier: 2 req/s. 0.6s spacing keeps a safety margin.
MIN_REQUEST_INTERVAL_S = 0.6
_last_request_at = 0.0

# Minimal similarity between the query and the best token run of display_name
# for a hit to count as the place we asked about ("Cieśnina Ormuz" vs
# "Płytka Cieśnina, Iława" scores well below this).
MIN_NAME_SIMILARITY = 0.75

# OSM classes that can be a geographic place worth tagging. Rejects exact-name
# hits on infrastructure — live E2E 2026-07-10: "Shahed" (the drone) matched a
# railway station in Shiraz (class=railway) and got tagged. Missing class is
# rejected too (conservative: every legitimate hit seen so far carried one).
PLAUSIBLE_OSM_CLASSES = {"natural", "water", "waterway", "place", "boundary", "landuse"}


def _api_key() -> str | None:
    from library.config_loader import load_config
    return load_config().get("LOCATIONIQ_API_KEY")


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _name_similarity(query: str, display_name: str) -> float:
    """Best fuzzy similarity between the query and any comma-separated part of display_name.

    display_name is hierarchical ("Kyiv, Ukraine"); the queried place is one of
    its parts, usually the first. Accents are stripped so "Kijow"/"Kijów"
    variants compare equal.
    """
    q = _strip_accents(query.lower().strip())
    best = 0.0
    for part in display_name.split(","):
        p = _strip_accents(part.lower().strip())
        if not p:
            continue
        best = max(best, SequenceMatcher(None, q, p).ratio())
    return best


def canonical_place_name(query: str, display_name: str) -> str:
    """The display_name part naming the queried place — the geocoder's canonical spelling.

    display_name is hierarchical ("Kijów, gmina Otmuchów, ..."); the part most
    similar to the query is the canonical spelling of the place itself. Inflected
    NER variants of one name ("Kijowa", "Moskwy") converge on the same form, so
    place_verification can build one miejsce-* tag instead of one per variant.
    Falls back to the query when display_name is empty.
    """
    parts = [p.strip() for p in (display_name or "").split(",") if p.strip()]
    if not parts:
        return query
    q = _strip_accents(query.lower().strip())
    best_part, best_score = parts[0], 0.0
    for part in parts:
        score = SequenceMatcher(None, q, _strip_accents(part.lower())).ratio()
        if score > best_score:
            best_part, best_score = part, score
    # The geocoder sometimes drops Polish letters ("Kijow, Ukraina"); never trade "Kijów" for that.
    name = query.strip()
    if not name.isascii() and best_part.isascii() and unidecode(name).lower() == best_part.lower():
        return name
    return best_part


def is_plausible_match(query: str, hit: dict) -> bool:
    """Does the geocoder hit plausibly refer to the queried place name?

    Guards against fuzzy false positives (name similarity) and against
    exact-name hits on non-places (OSM class allowlist — "Shahed" the drone
    vs a railway station named Shahed). It can't catch a *different real
    place with the same name and class* — that residual ambiguity is why the
    LLM relevance step exists in place_verification.
    """
    if hit.get("class") not in PLAUSIBLE_OSM_CLASSES:
        return False
    display_name = hit.get("display_name") or ""
    if not display_name:
        return False
    return _name_similarity(query, display_name) >= MIN_NAME_SIMILARITY


class GeocodeUnavailable(Exception):
    """The geocoder could not complete a query; this is not a cacheable miss."""


def geocode(query: str, countrycodes: str | None = None, *, raise_on_failure: bool = False) -> dict | None:
    """Geocode a place name. Returns the raw first hit, or None on miss/failure.

    With `raise_on_failure=True`, failures raise GeocodeUnavailable; only clean
    misses (404 or an empty list) return None. Default behavior is unchanged.

    `countrycodes` (ISO 3166-1 alpha-2, e.g. "sd") biases LocationIQ's ranking
    toward that country without touching the query text — appending a country
    name to `query` itself instead would make is_plausible_match() compare a
    now-longer query string against short display_name parts and fail (see
    geocode_aliases.GEOCODE_COUNTRY_HINTS' docstring).

    Rate-limited to the free-tier request spacing. Callers must cache results
    (geocode_cache) — this function performs a live API call every time.
    """
    global _last_request_at

    key = _api_key()
    if not key:
        logger.warning("LOCATIONIQ_API_KEY not configured — place verification disabled")
        if raise_on_failure:
            raise GeocodeUnavailable("LOCATIONIQ_API_KEY not configured")
        return None

    wait = MIN_REQUEST_INTERVAL_S - (time.monotonic() - _last_request_at)
    if wait > 0:
        time.sleep(wait)
    _last_request_at = time.monotonic()

    params = {"key": key, "q": query, "format": "json", "limit": 1, "accept-language": "pl,en"}
    if countrycodes:
        params["countrycodes"] = countrycodes

    try:
        # accept-language=pl: without it display_name comes back in English
        # ("Kyiv, Ukraine"), which made the name-similarity check reject the
        # Polish query "Kijów" (live E2E 2026-07-10)
        from library.external_service_events import observed_request
        resp = observed_request(
            service="locationiq", operation="geocode",
            request_fn=lambda: requests.get(
                SEARCH_URL,
                params=params,
                timeout=REQUEST_TIMEOUT_S,
            ),
            # LocationIQ uses 404 for a valid, non-geocodable name.
            success_fn=lambda response: response.ok or response.status_code == 404,
        )
        if resp.status_code == 404:
            # LocationIQ returns 404 "Unable to geocode" for a clean miss
            return None
        resp.raise_for_status()
        hits = resp.json()
        if not isinstance(hits, list) or (hits and not isinstance(hits[0], dict)):
            raise ValueError("Unexpected geocoder response shape")
        return hits[0] if hits else None
    except requests.RequestException as e:
        logger.warning("LocationIQ request failed for %r: %s", query, e)
        if raise_on_failure:
            raise GeocodeUnavailable(f"LocationIQ request failed for {query!r}") from e
        return None
    except ValueError as e:
        logger.warning("LocationIQ returned invalid JSON for %r: %s", query, e)
        if raise_on_failure:
            raise GeocodeUnavailable(f"LocationIQ returned invalid JSON for {query!r}") from e
        return None
