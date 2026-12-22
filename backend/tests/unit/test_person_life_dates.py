import pytest

from library import knowledge_sources, wikidata_life_dates
from library.db.models import Person
from library.person_life_dates import check_order, fill_life_dates, normalize_life_date


@pytest.mark.parametrize("value", ["1946", "1946-06", "1946-06-14", "-0100", "-0044-03-15"])
def test_accepts_partial_dates(value):
    assert normalize_life_date(f" {value} ") == value


@pytest.mark.parametrize("value", ["46", "1946-13", "1946-02-30", "14.06.1946", "0000", 1946])
def test_rejects_malformed_dates(value):
    with pytest.raises(ValueError):
        normalize_life_date(value)


def test_order_uses_common_precision():
    check_order("1946-06-14", "1946")
    check_order("-0100", "-0044")
    with pytest.raises(ValueError):
        check_order("1946", "1945-12-31")
    with pytest.raises(ValueError):
        knowledge_sources.validate_person_fields({"birth_date": "2000", "death_date": "1999"})


def _claim(time, precision, rank="normal"):
    return {"rank": rank, "mainsnak": {"datavalue": {"value": {"time": time, "precision": precision}}}}


def test_wikidata_dates_respect_precision_and_rank(monkeypatch):
    entity = {"claims": {
        "P569": [_claim("+1900-01-01T00:00:00Z", 11), _claim("+1937-02-21T00:00:00Z", 11, "preferred")],
        "P570": [_claim("+2020-00-00T00:00:00Z", 9, "deprecated"), _claim("+2026-00-00T00:00:00Z", 9)],
    }}
    century = {"claims": {"P569": [_claim("+1500-00-00T00:00:00Z", 7)]}}
    monkeypatch.setattr(wikidata_life_dates, "_get", lambda params: {"entities": {"Q1": entity, "Q2": century}})

    assert wikidata_life_dates.life_dates_for_qids(["Q1", "Q2"]) == {
        "Q1": {"birth_date": "1937-02-21", "death_date": "2026"}}


def test_fill_keeps_hand_entered_dates():
    person = Person(canonical_name="X", birth_date="1950")
    assert fill_life_dates(person, {"birth_date": "1951", "death_date": "2001-05"})
    assert (person.birth_date, person.death_date) == ("1950", "2001-05")
    assert not fill_life_dates(person, {})
