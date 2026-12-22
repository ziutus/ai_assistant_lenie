"""Document 11321: famous namesakes must supplement relevance hits."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from library.wikidata_client import MAX_CANDIDATES, search_persons


@pytest.fixture(autouse=True)
def no_event_database():
    with patch("library.external_service_events.record_external_service_event"):
        yield


@pytest.mark.parametrize("failed_sort", [None, "relevance", "incoming_links_desc"])
def test_search_merge_deduplicates_and_survives_either_http_failure(failed_sort):
    calls = []
    relevance = [f"Q{i}" for i in range(1, MAX_CANDIDATES + 1)]
    popular = ["Q7315", relevance[0]]

    def http_get(url, *, params, **kwargs):
        calls.append(params)
        if params["action"] == "query":
            sort = params.get("srsort", "relevance")
            assert params["srsearch"] == "Czajkowski haswbstatement:P31=Q5"
            assert params["srlimit"] == MAX_CANDIDATES
            if sort == failed_sort:
                raise requests.ConnectionError("mock search failure")
            qids = relevance if sort == "relevance" else popular
            body = {"query": {"search": [{"title": q} for q in qids]}}
        else:
            body = {"entities": {q: {"labels": {"pl": {"value": "Piotr Czajkowski" if q == "Q7315" else q}}}
                                 for q in params["ids"].split("|")}}
        response = MagicMock()
        response.json.return_value = body
        return response

    with patch("library.wikidata_client.requests.get", side_effect=http_get):
        result = search_persons("Czajkowski")
    expected = list(dict.fromkeys(
        ([] if failed_sort == "relevance" else relevance)
        + ([] if failed_sort == "incoming_links_desc" else popular)
    ))
    assert [c["qid"] for c in result] == expected
    assert len(calls) == 3
    assert "srsort" not in calls[0]
    assert calls[1]["srsort"] == "incoming_links_desc"
    assert calls[2]["action"] == "wbgetentities"
    assert calls[2]["ids"] == "|".join(expected)


def test_territory_picker_checks_supplemental_candidates_and_ambiguity():
    from library.person_territory_match import pick_wikidata_by_territory

    candidates = [{"qid": f"Q{i}"} for i in range(1, MAX_CANDIDATES + 1)] + [{"qid": "Q7315"}]
    assert pick_wikidata_by_territory(candidates, [{"wikidata_qid": "Q7315"}]) == "Q7315"
    assert pick_wikidata_by_territory(candidates, [{"wikidata_qid": "Q7315"}, {"wikidata_qid": "Q1"}]) is None


@pytest.mark.parametrize("claim,expected", [
    ({"P569": [{"mainsnak": {"datavalue": {"value": {"time": "+1871-02-27T00:00:00Z"}}}}],
      "P570": [{"mainsnak": {"datavalue": {"value": {"time": "+1949-04-12T00:00:00Z"}}}}]}, (1871, 1949)),
    ({}, (None, None)),
    ({"P569": [{"mainsnak": {"datavalue": {"value": {"time": "-0044-01-01T00:00:00Z"}}}}]}, (None, None)),
    ({"P569": [], "P570": [{"mainsnak": {"snaktype": "novalue"}}]}, (None, None)),
    ({"P569": [{"mainsnak": {"datavalue": {"value": {"time": "bad-date"}}}}]}, (None, None)),
    ({"P569": [{"mainsnak": {"datavalue": {"value": {"time": None}}}}]}, (None, None)),
])
def test_person_life_years_use_existing_entity_request(claim, expected):
    hits = {"query": {"search": [{"title": "Q6218580"}]}}
    entity = {"labels": {"en": {"value": "John Alexander Hammerton"}}, "claims": claim}
    with patch("library.wikidata_client._get", side_effect=[hits, hits, {"entities": {"Q6218580": entity}}]) as get:
        result = search_persons("John Tun")
    assert len(result) == 1
    assert (result[0]["birth_year"], result[0]["death_year"]) == expected
    assert get.call_count == 3
    assert get.call_args.args[0]["action"] == "wbgetentities"
    assert "claims" in get.call_args.args[0]["props"].split("|")
