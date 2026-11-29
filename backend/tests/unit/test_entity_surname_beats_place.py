"""Regression for document 11299 (YouTube), whose two sentences are:

Występując na marginesie szczytu europejskiego Meloni wczoraj ostrzegła, przed dopuszczeniem do tego, by konflikt Ukrainy z Rosją rozlał się na Morze Śródziemne
Tutaj, tutaj zresztą Meloni powiedziała natomiast, że nie ma zamiaru ograniczać wsparcia Rzymu dla Kijowa
"""

from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from library.entity_service import _drop_persons_named_like_places, _registry_surnames


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    with Session(engine) as session:
        session.execute(text("CREATE TABLE persons (canonical_name TEXT, wikidata_qid TEXT)"))
        session.execute(text("INSERT INTO persons VALUES (:name, :qid)"), [
            {"name": "Giorgia Meloni", "qid": "Q1"},
            {"name": "Marib", "qid": "Q2"},
            {"name": "Michael Jordan", "qid": "Q3"},
            {"name": "Jan Gaza", "qid": "Q4"},
            {"name": "Jan Żółć", "qid": "Q5"},
            {"name": "Anna Unknown", "qid": None},
            {"name": "Meloni Smith", "qid": "Q6"},
        ])
        yield session
    engine.dispose()


def groups(name="meloni", place_count=1):
    return {
        ("persName", name): {"count": 1, "variants": [name], "raw_lemmas": [name]},
        ("placeName", name): {"count": place_count, "variants": [name.title()], "raw_lemmas": [name]},
    }


@pytest.mark.parametrize("place_count", [1, 5])
def test_doc_11299_person_wins_regardless_of_counts(session, place_count, caplog):
    data = groups(place_count=place_count)
    with caplog.at_level("INFO"):
        assert _drop_persons_named_like_places(data, session) == []
    assert data == {("persName", "meloni"): {
        "count": 1 + place_count, "variants": ["meloni"], "raw_lemmas": ["meloni"],
    }}
    assert "NER folded placeName" in caplog.text


def test_real_lookup_filters_last_token_multiword_qid_and_exact_folding(session):
    assert _registry_surnames(session, {"meloni", "marib", "unknown", "zolc", "giorgia", "melon", "meloniego"}) == {
        "meloni", "zolc",
    }


@pytest.mark.parametrize("name", ["Marib", "Unknown", "Jordan", "Gaza"])
def test_guards_preserve_old_place_winner(session, name):
    data = groups(name)
    assert _drop_persons_named_like_places(data, session) == [name]
    assert list(data) == [("placeName", name)]
    assert data[("placeName", name)]["count"] == 2


def test_no_session_preserves_old_behavior():
    data = groups()
    assert _drop_persons_named_like_places(data) == ["meloni"]
    assert data[("placeName", "meloni")]["count"] == 2


def test_lookup_failure_preserves_old_behavior(caplog):
    session = MagicMock()
    session.execute.side_effect = RuntimeError("lookup unavailable")
    data = groups()
    assert _drop_persons_named_like_places(data, session) == ["meloni"]
    assert data[("placeName", "meloni")]["count"] == 2
    assert "surname lookup failed" in caplog.text
    session.begin_nested.assert_called_once()


@pytest.mark.parametrize("field", ["variants", "raw_lemmas"])
def test_multiword_place_forms_prevent_override(session, field):
    data = groups()
    data[("placeName", "meloni")][field].append("Villa Meloni")
    assert _drop_persons_named_like_places(data, session) == ["meloni"]


def test_gazetteer_place_name_with_shared_surname_variant(session):
    data = groups()
    place = data.pop(("placeName", "meloni"))
    data[("placeName", "Gaza")] = place
    assert _drop_persons_named_like_places(data, session) == ["meloni"]


def test_all_matching_place_types_are_folded_with_forms(session):
    data = groups()
    data[("placeName", "meloni")]["variants"].append("Meloniego")
    data[("geogName", "MELONI")] = {
        "count": 3, "variants": ["MELONI", "Melonim"], "raw_lemmas": ["meloni", "melon"],
    }
    assert _drop_persons_named_like_places(data, session) == []
    assert data == {("persName", "meloni"): {
        "count": 5, "variants": ["meloni", "Meloniego", "Melonim"], "raw_lemmas": ["meloni", "melon"],
    }}


def test_folded_diacritics_match(session):
    data = groups("zolc")
    assert _drop_persons_named_like_places(data, session) == []
    assert list(data) == [("persName", "zolc")]


@pytest.mark.parametrize("name", ["Giorgia Meloni", "Unrelated"])
def test_no_query_without_one_word_collision(name):
    session = MagicMock()
    data = groups()
    data[("persName", name)] = data.pop(("persName", "meloni"))
    data[("persName", name)]["variants"] = [name]
    assert _drop_persons_named_like_places(data, session) == []
    session.execute.assert_not_called()
