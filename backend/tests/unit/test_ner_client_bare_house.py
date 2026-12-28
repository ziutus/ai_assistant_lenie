"""A bare "dom" is no organization; after "biały" with a capital D it is the White House."""

import pytest

from library.ner_client import _resolve_bare_house


def _span(window, text, label="orgName"):
    start = window.index(text)
    return {"text": text, "label": label, "lemma": "dom", "start": start, "end": start + len(text)}


@pytest.mark.parametrize("window,cut,name", [
    ("Rzecznik białego Domu powiedział.", "Domu", "białego Domu"),
    ("Trump przyjął go w Białym Domu.", "Domu", "Białym Domu"),
    ("Dziś biały Dom rozważa cła.", "Dom", "biały Dom"),
])
def test_the_cut_white_house_is_put_back_together(window, cut, name):
    [entity] = _resolve_bare_house([_span(window, cut)], window)
    assert (entity["text"], entity["lemma"], entity["label"]) == (name, "Biały Dom", "orgName")
    assert window[entity["start"]:entity["end"]] == name


@pytest.mark.parametrize("window,cut", [
    ("Statek popłynie do domu.", "domu"),
    ("Kupili biały dom pod miastem.", "dom"),
    ("Nasz Dom jest otwarty.", "Dom"),
])
def test_a_bare_house_is_dropped(window, cut):
    assert _resolve_bare_house([_span(window, cut)], window) == []


def test_longer_names_and_persons_stay():
    window = "Dom Maklerski i pan Dom."
    entities = [_span(window, "Dom Maklerski"), {**_span(window, "Dom Maklerski"), "text": "Dom", "label": "persName"}]
    assert _resolve_bare_house(entities, window) == entities
