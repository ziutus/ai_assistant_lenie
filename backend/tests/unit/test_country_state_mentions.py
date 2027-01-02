"""Regression coverage for country adjectives paired with państwo (document 11365)."""

from collections import Counter

import pytest

from library.country_state_mentions import detect_country_state_mentions


def test_document_11365():
    text = (
        "Zbiór wiadomości wydobytych z urządzeń brytyjskiego biznesmana zamieszanego w spisek "
        "ujawnia skalę wspieranej przez chińskie państwo operacji wywiadowczej."
    )
    assert detect_country_state_mentions(text) == {"Chiny": Counter({"chińskie państwo": 1})}


@pytest.mark.parametrize("surface", [
    "Chińskie państwo", "chińskiego państwa", "chińskiemu państwu", "chińskim państwem", "chińskim państwie",
    "Państwo chińskie", "państwa chińskiego", "państwu chińskiemu", "państwem chińskim", "państwie chińskim",
])
def test_singular_agreement_in_both_word_orders(surface):
    assert detect_country_state_mentions(f"{surface} .") == {"Chiny": Counter({surface: 1})}


@pytest.mark.parametrize("text", [
    "chińskie państwa otrzymują",
    "Na Morzu Południowo-Chińskim państwa spoza regionu",
    "Polskie Państwo Podziemne",
    "Polskie państwo podziemne",
    "chińskiego państwo",
    "państwo chińskiego",
    "państwo chińskie operacje",
    "państwo Chińskie.",
    "państwo chińskie‑polskie.",
    "sąsiedzkie państwo",
])
def test_excluded_phrases(text):
    assert detect_country_state_mentions(text) == {}


def test_reversed_phrase_at_end_of_text():
    assert detect_country_state_mentions("państwo polskie") == {"Polska": Counter({"państwo polskie": 1})}


def test_overlaps_with_uppercase_raw_entities_only():
    text = "Delegacja chińskie państwo; chińskie państwo; chińskie\tpaństwo."
    raw = [
        {"start": 0, "end": text.index(";")},
        {"start": text.index(";") + 2, "end": text.index(";") + 2 + len("chińskie")},
    ]
    assert detect_country_state_mentions(text, raw) == {"Chiny": Counter({"chińskie państwo": 2})}
