"""Bare titles attributed to a person of the document (document 11355)."""

import json
from unittest.mock import MagicMock, patch

import pytest

from library.db.models import DocumentEntity
from library.entity_service import filter_entities_to_text, merge_document_entities
from library.person_title_mentions import refresh_title_mentions

TEXT = (
    "Policja usunęła zapisy o kontaktach Mette-Marit z Epsteinem. Usunięcia miała żądać sama księżna. "
    "Według dworu zabiegał o to ówczesny król Harald V.\n"
    "## Kontakty Mette-Marit\n"
    "Księżna szczególnie intensywnie kontaktowała się z Epsteinem. Epstein przyjechał na zaproszenie księżnej."
)


def person(name):
    return DocumentEntity(document_id=11355, entity_type="persName", entity_text=name, variants=[],
                          mention_count=1, source="ner")


def people():
    return [person("Mette-Marit"), person("Harald V"), person("Jeffrey Epstein")]


def answering(choose):
    def answer(prompt, **kwargs):
        mentions = json.loads(prompt.split("\n", 1)[1])["mentions"]
        return MagicMock(response_text=json.dumps({"mentions": [
            {"number": m["number"], "person": choose(m), "confidence": "high"} for m in mentions
        ]}))
    return answer


def run(rows, text=TEXT, choose=lambda m: "Mette-Marit", **kwargs):
    options = {"document_type": "webpage", "is_private": False, **kwargs}
    with patch("library.person_title_mentions.load_config", return_value={"NER_CONTEXT_MODEL": "test"}), patch(
        "library.ai.ai_ask", side_effect=answering(choose),
    ) as ask:
        refresh_title_mentions(rows, text, document_id=11355, **options)
    return ask


def test_bare_titles_go_to_the_person_and_are_counted():
    rows = people()
    run(rows)
    assert [m["form"] for m in rows[0].scoped_mentions] == ["księżna", "Księżna", "księżnej"]
    assert rows[0].variants == []
    assert rows[1].scoped_mentions is None  # "król Harald V" is a named mention, not a bare title
    entity = {"id": 1, "text": "Mette-Marit", "count": 4, "variants": [], "scoped_mentions": rows[0].scoped_mentions}
    lead = filter_entities_to_text({"persName": [entity]}, TEXT.split("\n## ")[0])["persName"][0]
    assert lead["count"] == 2
    assert lead["chapter_variants"] == ["Mette-Marit", "księżna"]


def test_one_uncertain_occurrence_drops_that_form_in_the_chapter():
    rows = people()
    text = "Mette-Marit, księżna, przeprosiła. Inna księżna milczała."
    run(rows, text, choose=lambda m: "uncertain" if "Inna [[" in m["context"] else "Mette-Marit")
    assert rows[0].scoped_mentions is None


def test_title_before_an_unknown_name_blocks_the_form():
    rows = people()
    run(rows, "Sama księżna przeprosiła. Potem księżna Diana została wspomniana.")
    assert rows[0].scoped_mentions is None


@pytest.mark.parametrize("options", [{"is_private": True}, {"document_type": "email"}])
def test_private_documents_are_not_sent(options):
    assert run(people(), **options).call_count == 0


def test_failure_keeps_previous_mentions():
    rows = people()
    rows[0].scoped_mentions = [{"form": "księżna", "quote": "sama księżna"}]
    run(rows, choose=lambda m: "spoza listy")
    assert rows[0].scoped_mentions == [{"form": "księżna", "quote": "sama księżna"}]


def test_person_merge_keeps_mentions():
    target, source = person("Mette-Marit"), person("Mette-Marit Tjessem")
    source.scoped_mentions = [{"form": "księżna", "quote": "sama księżna"}]
    merge_document_entities(source, target)
    assert target.scoped_mentions == source.scoped_mentions
