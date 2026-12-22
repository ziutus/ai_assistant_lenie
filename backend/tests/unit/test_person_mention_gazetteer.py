import pytest

from library.person_mention_gazetteer import merge_person_mentions


@pytest.mark.parametrize("ending", ["", "a", "owi", "iem", "u"])
@pytest.mark.parametrize("space", [" ", "\u00a0", "\t", "\n"])
def test_closed_forms_and_whitespace(ending, space):
    surface = f"Xi{space}Jinping{ending}"
    groups = {}
    merge_person_mentions(groups, f"Z {surface}, potem {surface}.", [])
    assert groups == {("persName", "Xi Jinping"): {
        "count": 2, "variants": [surface], "raw_lemmas": [surface],
    }}


@pytest.mark.parametrize("text", ["xi Jinping", "Xi jinping", "AXi Jinping", "Xi Jinpingiemx", "Xi-Jinping"])
def test_rejects_nonmatching_names(text):
    groups = {}
    merge_person_mentions(groups, text, [])
    assert groups == {}


@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize("standalone", [False, True])
def test_absorbs_ner_mentions_without_losing_standalone_fragments(full, standalone):
    surface = "Xi Jinpingiem" if full else "Jinpingiem"
    name = "Xi Jinping" if full else "Jinping"
    groups = {("persName", name): {"count": 1, "variants": [surface], "raw_lemmas": [name]}}
    raw = [{"text": surface, "label": "persName", "lemma": name}]
    text = "Xi Jinpingiem i Xi Jinpinga."
    if standalone:
        groups.setdefault(("persName", "Jinping"), {"count": 0, "variants": [], "raw_lemmas": ["Jinping"]})
        groups[("persName", "Jinping")]["count"] += 1
        groups[("persName", "Jinping")]["variants"].append("Jinpinga")
        raw.append({"text": "Jinpinga", "label": "persName", "lemma": "Jinping"})
        # Same surface inside and outside full names; only one was reported by NER.
        text = "Xi Jinpingiem i Xi Jinping. Jinpinga."
    merge_person_mentions(groups, text, raw)
    assert list(groups) == [("persName", "Xi Jinping")]
    assert groups[("persName", "Xi Jinping")]["count"] == 2 + standalone


def test_retains_standalone_occurrence_of_identical_surface():
    groups = {("persName", "Jinping"): {"count": 2, "variants": ["Jinpingiem"], "raw_lemmas": ["Jinping"]}}
    raw = [{"text": "Jinpingiem", "label": "persName", "lemma": "Jinping"}] * 2
    merge_person_mentions(groups, "Xi Jinpingiem i Jinpingiem.", raw)
    assert groups[("persName", "Xi Jinping")]["count"] == 2


def test_unrelated_groups_are_unchanged():
    groups = {("persName", "Trump"): {"count": 1, "variants": ["Trumpa"]}}
    merge_person_mentions(groups, "Xi Jinping i Trumpa", [{"text": "Trumpa", "label": "persName"}])
    assert groups[("persName", "Trump")] == {"count": 1, "variants": ["Trumpa"]}


def test_offsets_preserve_standalone_fragment_when_full_name_was_missed():
    text = "Xi Jinpinga i Jinpinga."
    start = text.rindex("Jinpinga")
    groups = {("persName", "Jinping"): {"count": 1, "variants": ["Jinpinga"], "raw_lemmas": ["Jinping"]}}
    raw = [{"text": "Jinpinga", "label": "persName", "lemma": "Jinping", "start": start, "end": start + 8}]
    merge_person_mentions(groups, text, raw)
    assert groups[("persName", "Xi Jinping")]["count"] == 2
