"""Regression coverage for lowercase country waters (document 11311)."""

from collections import Counter

import pytest

from library.country_gazetteer import canonical_country_name
from library.country_waters import detect_country_waters


def test_document_11311():
    text = "Świadczą o tym ich niedawne działania na wodach libijskich i na Morzu Bałtyckim."
    assert detect_country_waters(text) == {"Libia": Counter({"wodach libijskich": 1})}


def test_document_11311_with_lowercase_adjective_raw_entity():
    text = "Świadczą o tym ich niedawne działania na wodach libijskich i na Morzu Bałtyckim."
    start = text.find("libijskich")
    raw = [{"text": "libijskich", "label": "placeName", "lemma": "libijski", "pos": "ADJ",
            "start": start, "end": start + len("libijskich")}]
    assert detect_country_waters(text, raw) == {"Libia": Counter({"wodach libijskich": 1})}


@pytest.mark.parametrize("text", [
    "Wody Polskie", "Prezes Wód Polskich", "Wody polskie", "wody Polskie", "wody Libii",
    "wodny libijski", "wodach", "podwody polskie", "wody, polskie", "wody bardzo polskie",
    "morze libijskie", "wody nieznane", "",
])
def test_excluded_phrases(text):
    assert detect_country_waters(text) == {}


def test_lowercase_polish_waters():
    assert canonical_country_name("polskie") == "Polska"
    assert detect_country_waters("wody polskie") == {"Polska": Counter({"wody polskie": 1})}


@pytest.mark.parametrize("surface", [
    "wody libijskie", "wód libijskich", "wodach libijskich", "wodami libijskimi", "wodom libijskim",
])
def test_closed_heads_and_inflected_country(surface):
    assert detect_country_waters(surface) == {"Libia": Counter({surface: 1})}


@pytest.mark.parametrize("start,end", [(0, 12), (0, 4), (5, 12), (2, 8)])
def test_lowercase_start_overlapping_entity_does_not_suppress_mention(start, end):
    raw = [{"label": "orgName", "start": start, "end": end}]
    assert detect_country_waters("wody polskie", raw) == {"Polska": Counter({"wody polskie": 1})}


def test_uppercase_start_overlapping_entity_is_skipped():
    text = "Rada wody polskie"
    raw = [{"text": text, "label": "orgName", "start": 0, "end": len(text)}]
    assert detect_country_waters(text, raw) == {}


@pytest.mark.parametrize("offsets", [{}, {"start": 0}, {"start": None, "end": None}])
def test_missing_offsets_do_not_suppress_mentions(offsets):
    raw = [{"label": "orgName", "text": "wody polskie", **offsets}]
    assert detect_country_waters("wody polskie", raw) == {"Polska": Counter({"wody polskie": 1})}


def test_whitespace_counts_and_only_overlapping_occurrence_skipped():
    text = "Rada wód\tlibijskich; wód\n libijskich; wód libijskich"
    raw = [{"label": "orgName", "start": 0, "end": text.find(";")}]
    assert detect_country_waters(text, raw) == {"Libia": Counter({"wód libijskich": 2})}


def test_adjacent_entity_does_not_overlap():
    text = "wody polskie NATO"
    raw = [{"label": "orgName", "start": 12, "end": len(text)}]
    assert detect_country_waters(text, raw) == {"Polska": Counter({"wody polskie": 1})}
