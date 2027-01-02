"""Polish and English expansions of a concept: separate fields, but names for detection and ownership."""

import pytest

from library import concept_detection as detection
from library import concept_service as svc
from tests.unit.test_concept_registry import session  # noqa: F401  (fixture)

PL = "zagraniczna manipulacja informacją i ingerencja"
EN = "foreign information manipulation and interference"


def _fimi(session):  # noqa: F811
    concept, created = svc.create_concept(session, name="FIMI", expansion_pl=PL, expansion_en=EN)
    assert created
    return concept


def test_expansions_are_fields_not_aliases(session):  # noqa: F811
    item = svc.concept_to_dict(_fimi(session))
    assert (item["expansion_pl"], item["expansion_en"]) == (PL, EN)
    assert [alias["alias"] for alias in item["aliases"]] == ["FIMI"]


def test_detection_covers_inflected_expansions(session):  # noqa: F811
    concept = _fimi(session)
    text = (
        "Przeciwdziałanie FIMI, czyli zagranicznej manipulacji informacją i ingerencji (" + EN + "). "
        "Zagraniczną manipulację informacją i ingerencję bada ESDZ."
    )
    surfaces, count = detection.concept_surfaces(concept, text)
    assert count == 4
    assert "zagranicznej manipulacji informacją i ingerencji" in surfaces
    assert "Zagraniczną manipulację informacją i ingerencję" in surfaces
    assert EN in surfaces


def test_update_replaces_promotes_alias_and_clears(session):  # noqa: F811
    concept = _fimi(session)
    svc.update_concept(session, concept.id, expansion_pl="manipulacja z zagranicy")
    assert svc.expansions_of(concept)["expansion_pl"] == "manipulacja z zagranicy"
    svc.update_concept(session, concept.id, aliases=["obca ingerencja"])
    svc.update_concept(session, concept.id, expansion_pl="obca ingerencja", expansion_en=None)
    item = svc.concept_to_dict(concept)
    assert (item["expansion_pl"], item["expansion_en"]) == ("obca ingerencja", None)
    assert [alias["alias"] for alias in item["aliases"]] == ["FIMI"]


def test_expansion_names_are_owned_and_validated(session):  # noqa: F811
    concept = _fimi(session)
    assert svc.create_concept(session, name=EN)[0].id == concept.id
    other, _ = svc.create_concept(session, name="dezinformacja")
    with pytest.raises(svc.ConceptError) as taken:
        svc.update_concept(session, other.id, expansion_en=EN)
    assert taken.value.status == 409
    with pytest.raises(svc.ConceptError):
        svc.update_concept(session, concept.id, expansion_pl="fimi")
    with pytest.raises(svc.ConceptError):
        svc.update_concept(session, concept.id, expansion_pl=EN)


def test_linked_concept_item_gets_every_spelling_of_the_document(session):  # noqa: F811
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from library.entity_service import _add_concept_spellings

    concept = _fimi(session)
    documents = MagicMock()
    documents.get.return_value = SimpleNamespace(
        text_md=f"FIMI to zagranicznej manipulacji informacją i ingerencji ({EN}). FIMI.", byline=None, author=None,
    )
    item = {"text": "FIMI", "variants": [], "count": 2}
    _add_concept_spellings(documents, 1, item, concept)
    assert item["variants"] == ["zagranicznej manipulacji informacją i ingerencji", EN]
    assert item["count"] == 4


def test_marks_all_three_spellings_in_document_11423_sentence(session):  # noqa: F811
    text = (
        "W Szwecji oznacza to przeciwdziałanie FIMI, czyli zagranicznej manipulacji informacją i ingerencji "
        "(foreign information manipulation and interference)."
    )
    surfaces, _ = detection.concept_surfaces(_fimi(session), text)
    assert surfaces == ["FIMI", "zagranicznej manipulacji informacją i ingerencji", EN]
