from unittest.mock import MagicMock

import pytest

from library import entity_service, media_attribution
from library.media_attribution import find_attributed_outlets

OUTLETS = {
    "The Brussels Times": ["Brussels Times", "Brussels Timesa"],
    "Forbes": [],
    "Republika": ["Republiki"],
}


@pytest.mark.parametrize("text, name, surface", [
    ('Według "Brussels Times" rozmowy trwały.', "The Brussels Times", "Brussels Times"),
    ("Jak pisze „The Brussels Times”, umowa jest tajna.", "The Brussels Times", "The Brussels Times"),
    ("według belgijskiego dziennika Brussels Timesa", "The Brussels Times", "Brussels Timesa"),
    ("Według Forbesa majątek wzrósł.", "Forbes", "Forbesa"),
    ("Jak podaje amerykański magazyn „Forbes”, to rekord.", "Forbes", "Forbes"),
])
def test_finds_outlet_after_attribution(text, name, surface):
    assert find_attributed_outlets(text, OUTLETS) == {name: {surface: 1}}


@pytest.mark.parametrize("text", [
    "Brussels Times ma nową redakcję.",  # no attribution
    "Zdaniem senatora Forbesa to błąd.",  # a person, not the magazine
    "Według „Forbes Women” to rekord.",  # part of a longer title
    "Według NATO zagrożenie rośnie.",  # not a media organization
    "Według Republiki Czeskiej to błąd.",  # common word
    "Według forbesowskiej listy.",
])
def test_ignores_other_mentions(text):
    assert find_attributed_outlets(text, OUTLETS) == {}


def test_adds_group_only_when_the_model_missed_it(monkeypatch):
    monkeypatch.setattr(media_attribution, "registry_media_outlets", lambda session: OUTLETS)
    text = 'Według "Brussels Times" i według Forbesa.'
    groups = {("persName", "Forbes"): {"count": 1, "variants": ["Forbesa"]}}

    entity_service._add_attributed_media(MagicMock(), groups, text)

    assert groups[("orgName", "The Brussels Times")]["variants"] == ["Brussels Times"]
    assert ("orgName", "Forbes") not in groups


def test_retypes_nato_reported_as_a_place():
    groups = {("placeName", "Nato"): {"count": 2, "variants": ["NATO"], "raw_lemmas": ["Nato"]}}

    entity_service._retype_organization_acronyms(groups)

    assert groups == {("orgName", "NATO"): {"count": 2, "variants": ["NATO"], "raw_lemmas": ["NATO"]}}


def test_keeps_a_place_that_only_looks_like_the_acronym():
    groups = {("placeName", "Nato"): {"count": 1, "variants": ["Nato"]}}

    entity_service._retype_organization_acronyms(groups)

    assert list(groups) == [("placeName", "Nato")]
