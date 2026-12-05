"""Elliptical geographic names stay scoped to the sentence containing their head."""

from unittest.mock import MagicMock, patch

import pytest

from library.coordinated_geo_features import find_mentions, refresh_mentions
from library.db.models import DocumentEntity, EntityReviewDecision, NerExclusion
from library.entity_service import filter_entities_to_text, get_document_entities, merge_document_entities
from library.geo_feature_gazetteer import canonical_geo_feature_name

SENTENCE = ("Porównał politykę współczesnej Francji i Wielkiej Brytanii do historycznych prób "
            "odcięcia Rosji od Morza Bałtyckiego i Czarnego.")


def row(name="Morze Czarne", **kwargs):
    return DocumentEntity(document_id=11321, entity_type="placeName", entity_text=name,
                          mention_count=kwargs.pop("mention_count", 0), variants=kwargs.pop("variants", []),
                          source=kwargs.pop("source", "ner"), **kwargs)


@pytest.mark.parametrize("text,names,forms", [
    (SENTENCE, ["Morze Czarne"], ["Czarnego"]),
    ("Morzu Bałtyckim, Czarnym i Śródziemnym", ["Morze Czarne", "Morze Śródziemne"], ["Czarnym", "Śródziemnym"]),
    ("Morza Północnego i Bałtyckiego", ["Morze Bałtyckie"], ["Bałtyckiego"]),
    ("Morzem Czerwonym i Arabskim", ["Morze Arabskie"], ["Arabskim"]),
    ("mórz Bałtyckiego i Czarnego", ["Morze Czarne"], ["Czarnego"]),
    ("między Morzem Czarnym a Kaspijskim", ["Morze Kaspijskie"], ["Kaspijskim"]),
    ("Morzu Śródziemnym i Egejskim", ["Morze Egejskie"], ["Egejskim"]),
    ("Zatoki Perskiej oraz Omańskiej", ["Zatoka Omańska"], ["Omańskiej"]),
    ("Oceanu Indyjskiego czy Spokojnego", ["Ocean Spokojny"], ["Spokojnego"]),
    ("Kanału Sueskiego i Panamskiego", ["Kanał Panamski"], ["Panamskiego"]),
])
def test_detection(text, names, forms):
    found = find_mentions(text)
    assert list(found) == names
    assert [m["form"] for mentions in found.values() for m in mentions] == forms
    assert all(m["quote"] in text for mentions in found.values() for m in mentions)


@pytest.mark.parametrize("text", [
    "Zatoki Perskiej oraz Argentyny", "Zatoki Perskiej oraz Argentyny i Omańskiej",
    "Morza Bałtyckiego i Morza Czarnego", "Morza Bałtyckiego i czarnego",
    "Morza Bałtyckiego. Czarnego", "Morza Bałtyckiego i Nieznanego i Czarnego",
])
def test_no_invented_or_duplicate_places(text):
    assert find_mentions(text) == {}


@pytest.mark.parametrize("name,forms", [
    ("Morze Egejskie", ["Morza Egejskiego", "Morzu Egejskim", "Morzem Egejskim"]),
    ("Morze Azowskie", ["Morza Azowskiego", "Morzu Azowskim", "Morzem Azowskim"]),
])
def test_new_gazetteer_inflections(name, forms):
    assert all(canonical_geo_feature_name(form) == name for form in [name, *forms])


def test_refresh_is_idempotent_and_clears_stale_evidence():
    org = DocumentEntity(entity_type="orgName", scoped_mentions=[{"form": "koalicja", "quote": "koalicja"}])
    rows = [org, *refresh_mentions([], SENTENCE, 11321)]
    target = rows[1]
    before = list(target.scoped_mentions)
    assert refresh_mentions(rows, SENTENCE, 11321) == []
    assert target.scoped_mentions == before
    assert target.mention_count == 0 and target.variants == []
    refresh_mentions(rows, "Morza Bałtyckiego", 11321)
    assert target.scoped_mentions is None
    assert org.scoped_mentions == [{"form": "koalicja", "quote": "koalicja"}]


@pytest.mark.parametrize("excluded,expected", [("Czarnego", True), ("Morze Czarne", False)])
def test_exclusions_use_full_identity_only(excluded, expected):
    rules = [NerExclusion(entity_type="geogName", entity_text=excluded, scope="global")]
    assert bool(refresh_mentions([], SENTENCE, 11321, rules)) == expected


def test_manual_rename_and_merge_survivor_gets_fresh_evidence():
    target = row("Nowa nazwa", variants=["Morze Czarne"], source="manual")
    for _ in range(2):
        assert refresh_mentions([target], SENTENCE, 11321) == []
        assert len(target.scoped_mentions) == 1
    assert target.variants == ["Morze Czarne"]
    target.place_verification_status = "rejected"
    refresh_mentions([target], SENTENCE, 11321)
    assert target.scoped_mentions is None


@pytest.mark.parametrize("decision", ["deleted", "rejected", "renamed", "place_merged"])
def test_human_decisions_apply_to_scoped_only_rows(decision):
    from library.entity_overrides import apply_decisions

    rows = refresh_mentions([], SENTENCE, 11321)
    target = row("Inne morze")
    rows.append(target)
    details = {"new_text": "Nowa nazwa", "target_entity_text": "Inne morze", "source_entity_text": "Morze Czarne"}
    apply_decisions(MagicMock(), [EntityReviewDecision(entity_type="placeName", entity_text="Morze Czarne",
                                                     decision=decision, details=details)], rows)
    if decision in ("deleted", "rejected"):
        assert rows == [target]
    elif decision == "renamed":
        assert rows[0].entity_text == "Nowa nazwa" and rows[0].scoped_mentions
    else:
        assert rows == [target] and target.scoped_mentions
        assert target.mention_count == 0
        assert "Czarnego" not in target.variants


def test_read_path_counts_and_highlights_only_the_correct_chapter():
    rows = [row("Morze Bałtyckie", mention_count=1, variants=["Morza Bałtyckiego"])]
    rows.extend(refresh_mentions(rows, "## Historia\n" + SENTENCE + "\n## Inne\nCzarnego kota.", 11321))
    session = MagicMock()
    session.query.return_value.filter.return_value.order_by.return_value.all.return_value = rows
    grouped = get_document_entities(session, 11321)
    black = next(item for item in grouped["placeName"] if item["text"] == "Morze Czarne")
    assert black["count"] == 1 and black["variants"] == []
    local = filter_entities_to_text(grouped, SENTENCE)["placeName"]
    assert {item["text"]: item["chapter_variants"] for item in local} == {
        "Morze Bałtyckie": ["Morza Bałtyckiego"], "Morze Czarne": ["Czarnego"],
    }
    assert filter_entities_to_text(grouped, "Czarnego kota.")["placeName"] == []


def test_merge_keeps_evidence_and_does_not_duplicate_it():
    source = refresh_mentions([], SENTENCE, 11321)[0]
    target = row()
    merge_document_entities(source, target)
    merge_document_entities(source, target, add_count=False)
    assert target.scoped_mentions == source.scoped_mentions
    assert target.mention_count == 0 and target.variants == []


def test_service_refresh_regression_and_idempotency():
    from library.entity_service import refresh_document_entities
    from test_entity_service import _session_with_exclusions

    session = _session_with_exclusions([])
    raw = [{"text": "Morza Bałtyckiego", "lemma": "Morze Bałtyckie", "label": "geogName"}]
    with patch("library.entity_service.extract_entities", return_value=raw):
        for _ in range(2):
            rows = refresh_document_entities(session, 11321, SENTENCE)
            target = next(r for r in rows if r.entity_text == "Morze Czarne")
            assert target.mention_count == 0 and target.variants == []
            assert [m["form"] for m in target.scoped_mentions] == ["Czarnego"]


def test_scoped_only_place_is_geocoded_and_threshold_counts_all_occurrences():
    from library.place_verification import verify_document_places
    from test_place_verification import _session_with_entities, _resolved_geocode

    text = "\n".join([SENTENCE] * 3)
    target = refresh_mentions([], text, 11321)[0]
    geo = _resolved_geocode("Morze Czarne")
    session = _session_with_entities([target], cached_geocode=geo)
    with patch("library.place_context_classifier.classify_place_context_candidates", return_value=[]) as classify, \
         patch("library.place_verification._get_or_create_geocode", return_value=geo) as geocode, \
         patch("library.article_tagging.confirm_places_with_llm", return_value=[]):
        verify_document_places(session, MagicMock(id=11321, tags="", title=""), text)
    geocode.assert_called_once_with(session, "Morze Czarne")
    assert classify.call_args.args[2]["Morze Czarne"]["mentions"] == 3
    assert target.mention_count == 0


def test_sql_consumers_count_scoped_mentions():
    from sqlalchemy.dialects import postgresql
    from library.coordinated_geo_features import mention_count_expression

    sql = str(mention_count_expression().compile(dialect=postgresql.dialect()))
    assert "document_entities.mention_count + coalesce(jsonb_array_length(document_entities.scoped_mentions)" in sql


def test_full_and_scoped_mentions_count_once_each():
    text = "Morza Bałtyckiego i Czarnego. Morza Czarnego."
    target = row(mention_count=1, variants=["Morza Czarnego"])
    refresh_mentions([target], text, 11321)
    result = filter_entities_to_text({"placeName": [{
        "text": target.entity_text, "variants": target.variants,
        "count": 2, "scoped_mentions": target.scoped_mentions,
    }]}, text)["placeName"][0]
    assert result["count"] == 2
    assert set(result["chapter_variants"]) == {"Morza Czarnego", "Czarnego"}


def test_merging_mistyped_organization_does_not_erase_place_evidence():
    target = refresh_mentions([], SENTENCE, 11321)[0]
    before = list(target.scoped_mentions)
    source = DocumentEntity(entity_type="orgName", entity_text="Mistyped name", mention_count=1, variants=[])
    merge_document_entities(source, target)
    assert target.scoped_mentions == before
    assert target.mention_count == 1


@pytest.mark.parametrize("text", [
    "Morza Czerwonego i Arabskiej Republiki",
    "Morza Czerwonego i Arabskiego Półwyspu",
    "Morza Czerwonego i Arabskiego   Półwyspu i Czarnego",
    "Morza Czerwonego i Arabskiej i Czarnego",
    "Morzu Czerwonym i Arabskiego",
    "Morze Czerwone i Arabskim",
    "Zatoce Perskiej i Omańską",
    "Zatoką Perską i Omańskiej",
])
def test_chain_stops_at_disagreement_or_another_capitalized_name(text):
    assert find_mentions(text) == {}


@pytest.mark.parametrize("text,name,form", [
    ("Morza Czerwonego i Arabskiego", "Morze Arabskie", "Arabskiego"),
    ("Morzu Czerwonym i Arabskim", "Morze Arabskie", "Arabskim"),
    ("Morzu Arabskim i Czerwonym", "Morze Czerwone", "Czerwonym"),
    ("Morze Czerwone i Arabskie", "Morze Arabskie", "Arabskie"),
    ("Zatoce Perskiej i Omańskiej", "Zatoka Omańska", "Omańskiej"),
    ("Zatoką Perską i Omańską", "Zatoka Omańska", "Omańską"),
])
def test_agreeing_ending_classes(text, name, form):
    assert find_mentions(text) == {name: [{"form": form, "quote": text}]}


def test_invalid_later_name_preserves_only_previous_valid_mentions():
    found = find_mentions("Morza Bałtyckiego, Czarnego i Arabskiego Półwyspu i Czerwonego")
    assert list(found) == ["Morze Czarne"]
