import pytest

from library.ner_client import _apply_historical_states, aggregate_entities_detailed
from library.partial_date import clean_partial_date, ends_before_start


def _span(window, text, label):
    start = window.index(text)
    return {"text": text, "label": label, "lemma": text, "start": start, "end": start + len(text)}


def _names(entities):
    return [(entity["label"], entity["lemma"]) for entity in entities]


def test_split_name_becomes_one_state_without_present_day_country():
    window = "Galicja była częścią Austro-Węgier."
    spans = [_span(window, "Austro", "placeName"), _span(window, "Węgier", "placeName")]
    assert _names(_apply_historical_states(spans, window)) == [("placeName", "Austro-Węgry")]


def test_organization_label_is_replaced_and_missed_name_added():
    window = "III Rzesza i Imperium Osmańskie, potem Abisynię."
    result = _apply_historical_states([_span(window, "III Rzesza", "orgName")], window)
    assert _names(result) == [("placeName", "III Rzesza"), ("placeName", "Imperium Osmańskie"),
                              ("placeName", "Abisynia")]


def test_longer_place_wins_and_longer_organization_stays():
    window = "Mieszkał w Prusach Wschodnich. Wojska Związku Radzieckiego."
    spans = [_span(window, "Prusach Wschodnich", "geogName"), _span(window, "Wojska Związku Radzieckiego", "orgName")]
    assert _names(_apply_historical_states(spans, window)) == [
        ("geogName", "Prusach Wschodnich"), ("orgName", "Wojska Związku Radzieckiego"),
        ("placeName", "Związek Radziecki"),
    ]


def test_writer_prus_is_left_alone():
    window = "Bolesław Prus napisał Lalkę."
    spans = [_span(window, "Bolesław Prus", "persName")]
    assert _apply_historical_states(spans, window) == spans


@pytest.mark.parametrize("value", ["1921", "1921-03", "1921-03-18", "", None])
def test_partial_dates_accepted(value):
    assert clean_partial_date(value) == (value or None)


@pytest.mark.parametrize("value", ["21", "1921-13", "1921-02-30", "marzec 1921"])
def test_partial_dates_rejected(value):
    with pytest.raises(ValueError):
        clean_partial_date(value)


def test_end_before_start():
    assert ends_before_start("1921", "1920-12")
    assert not ends_before_start("1921-03-18", "1921")


def test_inflected_multiword_state_is_shown_in_nominative():
    window = "Sułtan Imperium Osmańskiego."
    result = aggregate_entities_detailed(_apply_historical_states([], window))
    assert list(result) == [("placeName", "Imperium Osmańskie")]
