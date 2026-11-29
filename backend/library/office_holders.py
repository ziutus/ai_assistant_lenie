"""Dated Wikidata office claims, cached for six hours. Fail closed."""
import copy
import time
from datetime import date

import requests
from unidecode import unidecode

from library import wikidata_client
from library.external_service_events import observed_request
from library.office_vocabulary import VOCABULARY
from library.wikidata_relations import USER_AGENT, WikidataError, claims, get_entities, labels, qualifier_date, target


class OfficeLookupError(RuntimeError):
    pass


_cache = {}


def cached(key, fetch):
    now = time.monotonic()
    if key not in _cache or now - _cache[key][0] >= 21600:
        value = fetch()
        _cache[key] = (now, value)
    return copy.deepcopy(_cache[key][1])


def _request(params):
    try:
        response = observed_request(service="wikidata", operation="office_lookup", request_fn=lambda: requests.get(
            wikidata_client.API_URL, params={"format": "json", **params},
            headers={"User-Agent": USER_AGENT}, timeout=wikidata_client.REQUEST_TIMEOUT_S))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("error"):
            raise ValueError("Invalid Wikidata response")
        return data
    except (requests.RequestException, ValueError, TypeError) as exc:
        raise OfficeLookupError("Nie udało się pobrać danych Wikidata") from exc


def country_qid(name):
    def fetch():
        data = _request({"action": "query", "list": "search", "srsearch": f"{name} haswbstatement:P297", "srlimit": 50})
        try:
            hits = data["query"]["search"]
            if not isinstance(hits, list):
                raise ValueError()
            if data.get("continue"):
                return None  # A truncated search cannot establish uniqueness.
            ids = [hit["title"] for hit in hits]
            if not ids:
                return None
            entities = _request({"action": "wbgetentities", "ids": "|".join(ids),
                                 "props": "labels|aliases", "languages": "pl"})["entities"]
            def fold(s):
                return unidecode(s).casefold().strip()
            matching = []
            for qid, entity in entities.items():
                names = [entity.get("labels", {}).get("pl", {}).get("value", "")]
                names += [a["value"] for a in entity.get("aliases", {}).get("pl", [])]
                if any(fold(n) == fold(name) for n in names):
                    matching.append(qid)
            return matching[0] if len(matching) == 1 else None
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise OfficeLookupError("Nieprawidłowa odpowiedź Wikidata") from exc
    return cached(("country", name), fetch)


def select_claims(rows, start, end, publication=False):
    preferred = [c for c in rows if c.get("rank") == "preferred"]
    result = []
    for claim in rows:
        if claim.get("rank") == "deprecated":
            continue
        first, last = qualifier_date(claim, "P580"), qualifier_date(claim, "P582")
        if first is None and not (publication and len(preferred) == 1 and claim is preferred[0]):
            continue
        if (first or date.min) <= end and (last or date.max) >= start:
            result.append(claim)
    return result


SPARQL_URL = "https://query.wikidata.org/sparql"
SPARQL_TIMEOUT_S = 30
SPARQL_MAX_RETRY_WAIT_S = 15
_DEFENSE_POSITION = "Q735015"
# Country item -> the office item: head of state (P1906) for "prezydent", head of government (P1313) otherwise.
_POSITION_PROPERTY = {"prezydent": "P1906", "premier": "P1313", "kanclerz": "P1313"}


def position_holders(position_qid, start, end):
    """Humans who held an office item between two dates (query service).

    A country item often lists only its current holder (the United States does), so history comes from the persons'
    own "position held" statements. Fictional office holders are excluded by requiring a human.
    """
    query = f"""SELECT DISTINCT ?person ?start ?end WHERE {{
  ?person wdt:P31 wd:Q5 ; p:P39 ?claim .
  ?claim ps:P39 wd:{position_qid} ; pq:P580 ?start .
  OPTIONAL {{ ?claim pq:P582 ?end }}
  FILTER NOT EXISTS {{ ?claim wikibase:rank wikibase:DeprecatedRank }}
  FILTER(?start <= "{end.isoformat()}T23:59:59Z"^^xsd:dateTime
         && (!BOUND(?end) || ?end >= "{start.isoformat()}T00:00:00Z"^^xsd:dateTime))
}}"""

    def ask():
        return observed_request(service="wikidata", operation="office_history", request_fn=lambda: requests.get(
            SPARQL_URL, params={"format": "json", "query": query},
            headers={"User-Agent": USER_AGENT}, timeout=SPARQL_TIMEOUT_S))

    def fetch():
        try:
            response = ask()
            if response.status_code == 429:
                time.sleep(_retry_wait(response))
                response = ask()
            response.raise_for_status()
            rows = response.json()["results"]["bindings"]
            return [(row["person"]["value"].rsplit("/", 1)[-1], row["start"]["value"][:10],
                     row["end"]["value"][:10] if "end" in row else None) for row in rows]
        except (requests.RequestException, KeyError, TypeError, AttributeError, ValueError) as exc:
            raise OfficeLookupError("Nie udało się pobrać historii urzędu z Wikidata") from exc

    return cached(("history", position_qid, start, end), fetch)


def _retry_wait(response):
    """Seconds to wait after "Too Many Requests": the server's Retry-After, capped."""
    try:
        wanted = int(response.headers.get("Retry-After", 5))
    except (TypeError, ValueError):
        wanted = 5
    return max(1, min(wanted, SPARQL_MAX_RETRY_WAIT_S))


def _iso(value):
    return value.isoformat() if value else None


def holders(code, country_name, start, end, *, publication=False):
    try:
        qid = _DEFENSE_POSITION if code == "us_secretary_of_defense" else country_qid(country_name)
        if not qid:
            return []
        entity = cached(("entity", qid), lambda: get_entities([qid]))[qid]
        selected = select_claims(claims(entity, VOCABULARY[code][2]), start, end, publication)
        tenures = [(target(c), qualifier_date(c, "P580"), qualifier_date(c, "P582")) for c in selected]
        tenures = [(person, _iso(first), _iso(last)) for person, first, last in tenures]
        # For the present the item's own claims are enough; for the past (or when they say nothing) ask for the
        # full history too and keep every answer, so a gap in one source never turns into a single wrong person.
        if not publication or not tenures:
            if code == "us_secretary_of_defense":
                positions = [_DEFENSE_POSITION]
            else:
                positions = [target(c) for c in claims(entity, _POSITION_PROPERTY[code])]
            for position in positions:
                tenures += position_holders(position, start, end)
        ids = sorted({person for person, _, _ in tenures})
        people = cached(("people", tuple(ids)), lambda: get_entities(ids)) if ids else {}
        result = []
        for person in ids:
            names = labels(people[person])
            if not names:
                continue
            own = [(first, last) for qid_, first, last in tenures if qid_ == person]
            starts = [first for first, _ in own if first]
            ends = [last for _, last in own]
            result.append(dict(qid=person, name=names[0], start=min(starts) if starts else None,
                               end=max(ends) if all(ends) else None, person_id=None))
        return result
    except (WikidataError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise OfficeLookupError("Nie udało się odczytać kadencji z Wikidata") from exc
