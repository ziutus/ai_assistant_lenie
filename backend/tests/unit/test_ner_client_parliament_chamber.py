"""A parliament chamber glued to a person's name (document 11365: "Izby Gmin Nusrat Ghani")."""

import pytest

from library.ner_client import _split_org_person_tail


def _split(surface):
    entity = {"text": surface, "label": "orgName", "lemma": surface, "start": 0, "end": len(surface)}
    return [(e["text"], e["label"]) for e in _split_org_person_tail([entity], surface, [])]


@pytest.mark.parametrize(("surface", "chamber", "person"), [
    ("Izby Gmin Nusrat Ghani", "Izby Gmin", "Nusrat Ghani"),
    ("Izbie Lordów David Cameron", "Izbie Lordów", "David Cameron"),
    ("Izba Reprezentantów Mike Johnson", "Izba Reprezentantów", "Mike Johnson"),
])
def test_chamber_and_person_are_split_without_a_second_mention(surface, chamber, person):
    assert _split(surface) == [(chamber, "orgName"), (person, "persName")]


@pytest.mark.parametrize("surface", [
    "Izby Gmin Wielkiej Brytanii",
    "Izby Gmin Ghani",
    "Izby Reprezentantów Stanów Zjednoczonych",
    "Rada Bezpieczeństwa Narodów Zjednoczonych",
])
def test_other_names_stay_whole(surface):
    assert _split(surface) == [(surface, "orgName")]
