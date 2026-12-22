"""Birth (P569) and death (P570) dates from Wikidata, for the person registry."""

import re

from library.person_life_dates import normalize_life_date
from library.wikidata_client import _get


def _claim_date(entity: dict, property_id: str) -> str | None:
    """The best non-deprecated time claim as ``[-]YYYY[-MM[-DD]]``.

    Wikidata precision: 9 = year, 10 = month, 11 = day. Coarser values (decade, century), "unknown value"
    and malformed claims stay unknown.
    """
    claims = (entity.get("claims") or {}).get(property_id) or []
    ranked = sorted((c for c in claims if isinstance(c, dict) and c.get("rank") != "deprecated"),
                    key=lambda c: c.get("rank") != "preferred")
    for claim in ranked:
        try:
            value = claim["mainsnak"]["datavalue"]["value"]
            precision = value["precision"]
            match = re.fullmatch(r"([+-])0*(\d{4,})-(\d{2})-(\d{2})T.*", value["time"])
        except (KeyError, TypeError):
            continue
        if not match or precision < 9:
            continue
        sign, year, month, day = match.groups()
        parts = [year, month, day][:min(precision, 11) - 8]
        try:
            return normalize_life_date(("-" if sign == "-" else "") + "-".join(parts))
        except ValueError:
            continue
    return None


def life_dates_for_qids(qids: list[str]) -> dict[str, dict]:
    """{qid: {birth_date, death_date}} for the QIDs with at least one known date (one request per 50).

    Any failure simply leaves the QID out - the dates are an enhancement."""
    result: dict[str, dict] = {}
    unique = [q for q in dict.fromkeys(qids) if re.fullmatch(r"Q\d{1,12}", q or "")]
    for start in range(0, len(unique), 50):
        data = _get({"action": "wbgetentities", "ids": "|".join(unique[start:start + 50]), "props": "claims"})
        for qid, entity in ((data or {}).get("entities") or {}).items():
            if not isinstance(entity, dict):
                continue
            dates = {"birth_date": _claim_date(entity, "P569"), "death_date": _claim_date(entity, "P570")}
            if any(dates.values()):
                result[qid] = dates
    return result


def life_dates_for_qid(qid: str) -> dict:
    return life_dates_for_qids([qid]).get(qid, {})
