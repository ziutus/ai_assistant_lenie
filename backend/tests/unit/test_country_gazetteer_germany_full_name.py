"""Doc #11326: Germany's official name must merge with its short forms."""

import pytest

from library import country_gazetteer, ner_client


SOURCE_SENTENCE = (
    "…osłabiły poparcie dla partii rządzących Niemcami od momentu powstania "
    "Republiki Federalnej Niemiec. Trzeba pamiętać…"
)


@pytest.mark.parametrize(
    "mention",
    [
        "Republiki Federalnej Niemiec",
        "Republika Federalna Niemiec",
        "Republice Federalnej Niemiec",
        "Federalnej Republiki Niemiec",
    ],
)
def test_full_name_normalizes_without_double_counting(mention):
    assert country_gazetteer.canonical_country_name(mention) == "Niemcy"
    assert [c.name_pl for c in country_gazetteer.detect_countries(mention)] == ["Niemcy"]
    assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(mention)] == [("Niemcy", 1)]


@pytest.mark.parametrize(
    "mention",
    ["Republika Południowej Afryki", "Republika Czeska", "Republika Federalna Brazylii"],
)
def test_other_republics_keep_existing_canonical_result(mention):
    # These complete names do not currently have a gazetteer variant.
    assert country_gazetteer.canonical_country_name(mention) is None


def test_doc_11326_source_sentence_counts_two_mentions():
    assert [c.name_pl for c in country_gazetteer.detect_countries(SOURCE_SENTENCE)] == ["Niemcy"]
    assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(SOURCE_SENTENCE)] == [("Niemcy", 2)]


def test_doc_11326_org_name_merges_with_short_country_mentions():
    entities = [
        {"text": "Niemcami", "label": "placeName", "lemma": "Niemcy", "pos": "PROPN"},
        {
            "text": "Republiki Federalnej Niemiec",
            "label": "orgName",
            "lemma": "Republika Federalna Niemiec",
            "pos": "PROPN",
        },
    ]
    assert all(entity["text"] in SOURCE_SENTENCE for entity in entities)
    # A separate short mention must join the same group as the source spans.
    entities.append({"text": "Niemiec", "label": "placeName", "lemma": "Niemcy", "pos": "PROPN"})
    groups = ner_client.aggregate_entities_detailed(entities)
    assert set(groups) == {("placeName", "Niemcy")}
    germany = groups[("placeName", "Niemcy")]
    assert germany["count"] == 3
    assert set(germany["variants"]) == {"Niemcami", "Republiki Federalnej Niemiec", "Niemiec"}
