"""Document 11321: oblique surnames in a YouTube transcript must reach the LLM."""

from unittest.mock import MagicMock, patch

import pytest

from library.db.models import DocumentEntity, DocumentPerson, PersonAlias
from library.person_registry import CONFIDENCE_WIKIDATA, resolve_document_persons


SENTENCE = (
    "Pieskow oczywiście rozpamiętywał historię, przywoływał Tołstoja, Dostojewskiego, "
    "Czajkowskiego, powiedział, uważają Rosjan za Azjatów."
)


@pytest.mark.parametrize("mention,query,label,qid", [
    ("Czajkowskiego", "Czajkowski", "Piotr Czajkowski", "Q7315"),
    ("Dostojewskiego", "Dostojewski", "Fiodor Dostojewski", "Q991"),
    ("Tołstoja", "Tołstoja", "Lew Tołstoj", "Q7243"),
])
def test_document_11321_keeps_surface_for_context_and_storage(mention, query, label, qid):
    entity = DocumentEntity(entity_text=mention, entity_type="persName")
    session = MagicMock()
    session.query.return_value.filter.return_value.all.return_value = [entity]
    session.execute.return_value.scalars.return_value.first.return_value = None
    doc = MagicMock(id=11321, title="YouTube transcript", tags=[], published_on=None, ingested_at=None)
    candidates = [{"qid": qid, "label": label, "description": "writer or composer"}]
    with patch("library.person_registry._persons_linked_to_document", return_value=[]), \
            patch("library.person_registry._territory_people", return_value=[]), \
            patch("library.pseudonym_detector.detect_pseudonyms", return_value=[]), \
            patch("library.wikidata_client.search_persons",
                  side_effect=lambda name: candidates if name == query else []) as search, \
            patch("library.article_tagging.confirm_person_with_llm", return_value=qid) as llm:
        result = resolve_document_persons(session, doc, SENTENCE, only_names=[mention])
    search.assert_called_once_with(query)
    llm.assert_called_once()
    assert llm.call_args.args == (SENTENCE, doc.title, mention, candidates)
    assert llm.call_args.kwargs["reference_date"] is None
    assert result["linked"] == [(mention, label, CONFIDENCE_WIKIDATA)]
    added = [call.args[0] for call in session.add.call_args_list]
    assert any(isinstance(row, PersonAlias) and row.alias == mention for row in added)
    assert any(isinstance(row, DocumentPerson) and row.raw_mention == mention for row in added)
    assert entity.entity_text == mention


@pytest.mark.parametrize("mention,query", [
    (stem + ending, stem + nominative)
    for stem, nominative, endings in [
        ("Czajkow", "ski", ("skiego", "skiemu", "skim")),
        ("Krasi", "cki", ("ckiego", "ckiemu", "ckim")),
        ("Zawa", "dzki", ("dzkiego", "dzkiemu", "dzkim")),
    ]
    for ending in endings
] + [(name, name) for name in (
    "Kowalska", "Kowalskiej", "Kowalską", "Muskiem", "Nowaka", "Piotra Czajkowskiego", "Czajkowski",
)])
def test_search_normalization_is_limited_to_closed_single_word_suffixes(mention, query):
    from library.person_registry import adjectival_surname_nominative, is_surname_mention, label_matches_mention

    assert adjectival_surname_nominative(mention) == query
    if mention != query:
        assert is_surname_mention(mention, "Jan " + query)
        assert label_matches_mention(mention, "Jan " + query)
