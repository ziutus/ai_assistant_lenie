"""Inflections the gazetteer misses, and office history from the Wikidata query service."""
from datetime import date
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from library import office_holders as wd  # noqa: E402
from library import office_mentions_service as service  # noqa: E402
from library.office_vocabulary import detect_mentions, sentence_at  # noqa: E402


@pytest.mark.parametrize("phrase,country", [
    ("francuskiego prezydenta", "francja"), ("szwedzki premier", "szwecja"), ("egipski prezydent", "egipt"),
    ("premier Węgier", "wegry"), ("premier Republiki Południowej Afryki", "republika-poludniowej-afryki"),
    ("ministrem obrony USA", None), ("ministra obrony Stanów Zjednoczonych", None),
])
def test_inflected_adjectives_genitives_and_minister(phrase, country):
    rows = detect_mentions(f"Mówił o tym {phrase}.")

    assert [(row["phrase"], row["country_slug"]) for row in rows] == [(phrase, country)]


def claim(qid, start=None):
    qualifiers = {}
    if start:
        qualifiers["P580"] = [{"datavalue": {"value": {"time": f"+{start}T00:00:00Z", "precision": 11}}}]
    return {"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": qid}}}, "qualifiers": qualifiers}


def history_setup(monkeypatch, country_claims, history):
    wd._cache.clear()
    asked = []
    monkeypatch.setattr(wd, "country_qid", lambda name: "Q30")
    entities = {"Q30": {"claims": {"P35": country_claims, "P1906": [claim("Q11696")]}},
                "Q1": {"labels": {"pl": {"value": "Obecny"}}}, "Q2": {"labels": {"pl": {"value": "Dawny"}}}}
    monkeypatch.setattr(wd, "get_entities", lambda ids: {qid: entities[qid] for qid in ids})
    monkeypatch.setattr(wd, "position_holders", lambda position, start, end: asked.append(position) or history)
    return asked


def test_history_comes_from_the_office_item_for_past_dates(monkeypatch):
    asked = history_setup(monkeypatch, [claim("Q1", "2025-01-20")], [("Q2", "1933-03-04", "1945-04-12")])

    found = wd.holders("prezydent", "Stany Zjednoczone", date(1945, 1, 1), date(1945, 12, 31))

    assert asked == ["Q11696"]
    assert [(h["qid"], h["start"], h["end"]) for h in found] == [("Q2", "1933-03-04", "1945-04-12")]


def test_current_holder_needs_no_history_query(monkeypatch):
    asked = history_setup(monkeypatch, [claim("Q1", "2025-01-20")], [])

    found = wd.holders("prezydent", "Stany Zjednoczone", date(2026, 1, 1), date(2026, 1, 1), publication=True)

    assert asked == []
    assert [h["qid"] for h in found] == ["Q1"]


def test_history_retries_once_after_too_many_requests(monkeypatch):
    wd._cache.clear()
    row = {"person": {"value": "http://www.wikidata.org/entity/Q2"}, "start": {"value": "1933-03-04T00:00:00Z"}}
    answers = iter([
        SimpleNamespace(status_code=429, headers={"Retry-After": "120"}),
        SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None,
                        json=lambda: {"results": {"bindings": [row]}}),
    ])
    waits = []
    monkeypatch.setattr(wd, "observed_request", lambda **kwargs: next(answers))
    monkeypatch.setattr(wd.time, "sleep", waits.append)

    assert wd.position_holders("Q11696", date(1945, 1, 1), date(1945, 12, 31)) == [("Q2", "1933-03-04", None)]
    assert waits == [wd.SPARQL_MAX_RETRY_WAIT_S]


@pytest.mark.parametrize("quote,named", [
    ("**Porozumienie podpisali premier Belgii Bart De Wever i prezydent Francji.**", True),
    ("Spotkali premier Belgii Barta De Wevera.", True),
    ("Spotkali premier Belgii, Bart De Wever, oraz inni.", True),
    ("Premier Belgii wydał oświadczenie.", False),
    ("Premier Belgii Emmanuel Macron to błąd.", False),
])
def test_name_next_to_office_confirms(quote, named):
    row = SimpleNamespace(anchor_quote=quote, phrase="premier Belgii" if "premier" in quote else "Premier Belgii")
    session = SimpleNamespace(get=lambda *a: None, scalars=lambda q: SimpleNamespace(all=lambda: []))

    result = service.compare_with_text(session, SimpleNamespace(id=1), row, {"name": "Bart De Wever"})

    assert result == (named, None)


def test_sentence_stops_at_bold_end_and_list_items():
    text = "Fakty:\n\n* **Pierwszy punkt.**\n* **Drugi punkt o premier Belgii.**\n* Trzeci"
    start = text.index("premier")

    assert sentence_at(text, start, start + 7) == "* **Drugi punkt o premier Belgii.**"
