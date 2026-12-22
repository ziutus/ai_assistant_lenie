from library.information_provenance import extract_ner_cited_sources
from library.org_generic_nouns import is_generic_bare, is_generic_group


def test_bare_forms_in_any_case_are_generic():
    for name in ("trybunał", "Trybunału", " TRYBUNAŁÓW "):
        assert is_generic_bare(name)


def test_proper_names_and_empty_are_not_generic():
    for name in ("Trybunał Konstytucyjny", "Międzynarodowy Trybunał Karny", "Senat", "", None):
        assert not is_generic_bare(name)


def test_group_needs_every_spelling_bare():
    assert is_generic_group("trybunał", ["Trybunału"])
    assert not is_generic_group("trybunał", ["Trybunał Konstytucyjny"])


def test_bare_noun_is_never_a_cited_source():
    text = "Trybunał ustalił jednak, że czterech członków izby nie może głosować."
    assert extract_ner_cited_sources(text, [{"text": "trybunał", "variants": ["Trybunał"]}]) == []
    assert extract_ner_cited_sources(text, ["trybunał"]) == []


def test_named_tribunal_still_a_source():
    text = "Międzynarodowy Trybunał Karny ustalił, że sprawa trwa."
    result = extract_ner_cited_sources(text, [{"text": "Międzynarodowy Trybunał Karny", "variants": []}])
    assert [item["canonical_name"] for item in result] == ["Międzynarodowy Trybunał Karny"]
