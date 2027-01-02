"""Weapon names after an indicator noun; the sentence of doc #11416 is the reported case."""

from unittest.mock import MagicMock, patch

import pytest

from library.named_weapon_detector import detect_named_weapons

SENTENCE = "Porozumienie nie zakłada rozmieszczenia francuskich samolotów bojowych Rafale na terytorium Belgii."


def test_the_whole_phrase_is_the_surface_form():
    assert detect_named_weapons(SENTENCE) == {
        "Rafale": {"count": 1, "variants": ["francuskich samolotów bojowych Rafale"], "phrases": 1},
    }


@pytest.mark.parametrize("text, name", [
    ("Francuskie samoloty Rafale wylądowały.", "Rafale"),
    ("pocisków manewrujących Storm Shadow", "Storm Shadow"),
    ("system przeciwlotniczy SAMP/T NG", "SAMP/T NG"),
    ("Kijów czeka na systemy Patriot.", "Patriot"),
    ("Śmigłowce Black Hawk.", "Black Hawk"),
])
def test_accepted_names(text, name):
    assert name in detect_named_weapons(text)


@pytest.mark.parametrize("text", [
    "Drony Iranu spadły.", "Samolot Putina wylądował.", "Stracono czołgu Kremla.", "Czołgi Rosji stoją.",
    "System Windows przestał działać.", "Leciał samolotem DHL.", "SAMOLOT MYŚLIWSKI ROZBITY",
    "Samoloty bojowe wystartowały.",
])
def test_rejected_words(text):
    assert detect_named_weapons(text) == {}


def test_other_mentions_of_a_confirmed_name_are_counted():
    result = detect_named_weapons("Myśliwce Rafale są drogie. Belgia nie kupi Rafale.")
    assert result["Rafale"]["count"] == 2


def _groups():
    return {("persName", "Rafale"): {"count": 1, "variants": ["Rafale"], "raw_lemmas": []}}


def test_the_mistyped_person_becomes_a_product():
    from library.entity_service import _add_named_weapons

    groups = _groups()
    with patch("library.organization_registry.resolve_alias", return_value=None):
        _add_named_weapons(MagicMock(), groups, SENTENCE)
    assert list(groups) == [("productName", "Rafale")]
    assert groups[("productName", "Rafale")]["variants"] == ["francuskich samolotów bojowych Rafale"]


def test_a_person_of_the_document_is_not_a_weapon():
    from library.entity_service import _add_named_weapons

    groups = {("persName", "Elon Musk"): {"count": 1, "variants": [], "raw_lemmas": []}}
    with patch("library.organization_registry.resolve_alias", return_value=None):
        _add_named_weapons(MagicMock(), groups, "Spadła rakieta Muska.")
    assert list(groups) == [("persName", "Elon Musk")]


def test_a_typed_organization_is_not_a_weapon():
    from library.entity_service import _add_named_weapons

    groups = {}
    organization = MagicMock(organization_type="company")
    with patch("library.organization_registry.resolve_alias", return_value=organization):
        _add_named_weapons(MagicMock(), groups, "Kupili samoloty Embraer.")
    assert groups == {}
