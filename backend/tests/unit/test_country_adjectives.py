import pytest

from library.country_adjectives import country_from_adjective, detect_country_adjectives
from library.country_gazetteer import detect_countries


def found(text):
    return {item["name"]: item["count"] for item in detect_country_adjectives(text)}


def test_adjectives_in_any_case_name_their_country():
    assert detect_country_adjectives("To służy szwedzkim interesom i szwedzkiej armii.") == [
        {"name": "Szwecja", "variants": ["szwedzkim", "szwedzkiej"], "count": 2}]


@pytest.mark.parametrize("word,country", [
    ("rosyjscy", "Rosja"), ("amerykańscy", "Stany Zjednoczone"), ("niemieccy", "Niemcy"),
    ("francuscy", "Francja"), ("polscy", "Polska"), ("włoscy", "Włochy"),
])
def test_masculine_personal_plural(word, country):
    assert country_from_adjective(word) == country


def test_compound_counts_both_countries():
    assert found("podczas rosyjsko-ukraińskich rozmów") == {"Rosja": 1, "Ukraina": 1}


@pytest.mark.parametrize("text", [
    "kraje południowo-amerykańskie", "uczy się języka polskiego", "mówił po polsku",
    "kredyt we frankach, czyli frank szwajcarski", "ser szwajcarski", "użył klucza francuskiego",
    "Arabia Saudyjska ogłosiła", "Federacja Rosyjska", "Polska ogłosiła", "Polska armia",
])
def test_not_a_country_adjective(text):
    assert found(text) == {}


def test_capitalised_adjective_at_the_start_of_a_sentence():
    assert found("Rosyjskie ataki trwają. Czy to szkodzi? Niemiecki wywiad milczy.") == {"Rosja": 1, "Niemcy": 1}


@pytest.mark.parametrize("text", ["komórka", "komornik zajął", "Daniel zjadł danie", "siwe włosy"])
def test_gazetteer_ignores_lookalike_words(text):
    assert detect_countries(text) == []


@pytest.mark.parametrize("text,country", [
    ("premier Danii", "Dania"), ("włoski rząd", "Włochy"), ("we Włoszech", "Włochy"), ("flaga Komorów", "Komory"),
])
def test_gazetteer_still_finds_the_country(text, country):
    assert [entry.name_pl for entry in detect_countries(text)] == [country]
