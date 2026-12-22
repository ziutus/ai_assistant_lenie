"""Chapter-scoped common nouns: real Yemen/Spain transcript, document 11299."""

import json
from copy import deepcopy
from unittest.mock import MagicMock, patch

import pytest

from library.db.models import DocumentEntity
from library.entity_service import filter_entities_to_text, get_document_entities, merge_document_entities
from library.org_bare_heads import find_batches, refresh_scoped_mentions

NAME = "Koalicja na rzecz Przywrócenia Prawowitej Władzy w Jemenie"
VARIANT = "koalicja na rzecz przywrócenia praworządności w Jemenie"
YEMEN = (
    "Koalicja na rzecz natomiast oczywiście w odpowiedzi na to " + VARIANT +
    " poinformowała o zniszczeniu Platformy Wyrzutni rakiet balistycznych w Alhudajdzie. "
    "Koalicja początkowo ogłosiła, że atak miał miejsce po południu. "
    "intensywne bombardowania tej koncentracji przez lotnictwo koalicji saudyjskiej. "
    "26 listopada znowu jemeńskie media donosiło kolejnych intensywnych nalotach koalicji na Abian."
)
SPAIN = (
    "Tak, czyli w sumie 180, 190 mandatów miałaby ewentualna koalicja Partii Ludowej z VOXem. "
    "Natomiast jest sześć mniej więcej płaszczyzn, które się zmienią pod rządami tej nowej koalicji."
)
TEXT = "## Huti szykują ofensywę, uderzyli w Dżezzan\n" + YEMEN + "\n## Hiszpania - co się zmieni po wyborach.\n" + SPAIN


def row(name=NAME, source="manual"):
    return DocumentEntity(id=1, document_id=11299, entity_type="orgName", entity_text=name,
                          variants=[VARIANT, "koalicji saudyjskiej"] if name == NAME else [name],
                          mention_count=2, source=source)


def answer(prompt, **kwargs):
    mentions = json.loads(prompt.split("\n", 1)[1])["mentions"]
    return MagicMock(response_text=json.dumps({"mentions": [
        {"number": m["number"], "refers": True, "confidence": "high"} for m in mentions
    ]}))


@pytest.fixture
def model():
    with patch("library.org_bare_heads.load_config", return_value={"NER_CONTEXT_MODEL": "test"}), patch(
        "library.ai.ai_ask", side_effect=answer,
    ) as ask:
        yield ask


@pytest.mark.parametrize("source", ["manual", "ner"])
def test_real_chapters_and_no_identity_writes(model, source):
    target = row(source=source)
    before = deepcopy(target.variants)
    refresh_scoped_mentions([target], TEXT, "Jemen", 11299)
    assert [m["form"] for m in target.scoped_mentions] == ["Koalicja", "Koalicja", "koalicji"]
    assert target.variants == before
    assert target.mention_count == 2
    assert target.source == source
    assert model.call_count == 1
    kwargs = model.call_args.kwargs
    assert kwargs["operation"] == "ner_org_bare_head_verification"
    assert kwargs["document_id"] == 11299
    assert kwargs["temperature"] == 0
    assert kwargs["response_format"]["json_schema"]["strict"] is True
    assert "Hiszpania" not in model.call_args.args[0]
    assert all(m["quote"] in YEMEN and m["prompt_version"] == kwargs["prompt_version"] for m in target.scoped_mentions)


def test_two_eligible_coalitions_skip_chapter_without_call(model):
    targets = [row(), row("Koalicja Obywatelska")]
    refresh_scoped_mentions(targets, YEMEN + " Koalicja Obywatelska mówi.")
    assert all(r.scoped_mentions is None for r in targets)
    model.assert_not_called()


def test_prompt_marks_only_its_own_nearby_mention_at_chapter_edges(model):
    target = row("Koalicja Nowa")
    body = "Koalicja działa. Koalicja Nowa wspiera koalicję"
    text = "## Przed\nObcy tekst.\n## Właściwy\n" + body + "\n## Po\nInny tekst."
    refresh_scoped_mentions([target], text)
    model.assert_called_once()
    mentions = json.loads(model.call_args.args[0].split("\n", 1)[1])["mentions"]
    assert mentions == [
        {"number": 1, "form": "Koalicja",
         "context": "[[Koalicja]] działa. Koalicja Nowa wspiera koalicję"},
        {"number": 2, "form": "koalicję",
         "context": "Koalicja działa. Koalicja Nowa wspiera [[koalicję]]"},
    ]
    assert "Oceniaj tylko słowo oznaczone [[...]]" in model.call_args.kwargs["system_prompt"]
    assert [mention["form"] for mention in target.scoped_mentions] == ["Koalicja", "koalicję"]
    assert all(mention["quote"] in body and "[[" not in mention["quote"] and "]]" not in mention["quote"]
               for mention in target.scoped_mentions)


def test_closed_forms_whole_words_followers_and_name_spans(model):
    target = row()
    text = VARIANT + ". koalicji saudyjskiej. koalicji Partii Ludowej. Koalicyjny koalicjanci. "
    text += "koalicję poparto. koalicją kierowano. koalicjo działaj. KOALICJA działa."
    refresh_scoped_mentions([target], text)
    assert [m["form"] for m in target.scoped_mentions] == ["koalicję", "koalicją", "koalicjo", "KOALICJA"]


def test_individual_verdicts_low_confidence_and_unnamed_other(model):
    model.side_effect = None
    model.return_value.response_text = json.dumps({"mentions": [
        {"number": 1, "refers": False, "confidence": "high"},
        {"number": 2, "refers": True, "confidence": "medium"},
        {"number": 3, "refers": True, "confidence": "low"},
    ]})
    target = row()
    refresh_scoped_mentions([target], TEXT)
    assert len(target.scoped_mentions) == 1
    assert "początkowo" in target.scoped_mentions[0]["quote"]


@pytest.mark.parametrize("bad", ["{", "null", "[]", '{"mentions":[]}',
                                 '{"mentions":[{"number":true,"refers":true,"confidence":"high"}]}'])
def test_invalid_or_truncated_response_keeps_previous(model, bad):
    target = row()
    previous = [{"form": "Koalicja", "quote": "poprzednia Koalicja"}]
    target.scoped_mentions = previous
    model.side_effect = None
    model.return_value.response_text = bad
    refresh_scoped_mentions([target], TEXT)
    assert target.scoped_mentions is previous


def test_any_failed_batch_preserves_entire_row_but_other_rows_finish(model):
    target, other = row(), row("Koalicja Obywatelska")
    previous = [{"form": "koalicja", "quote": "poprzednia koalicja"}]
    target.scoped_mentions = previous
    text = VARIANT + ". " + "Koalicja działa. " * 13 + "\n## Inny\nKoalicja Obywatelska. Koalicja działa."
    batches = find_batches([target, other], text)
    assert [len(b["mentions"]) for b in batches] == [12, 1, 1]

    def sometimes_fails(prompt, **kwargs):
        data = json.loads(prompt.split("\n", 1)[1])
        if data["organization"] == NAME and len(data["mentions"]) == 1:
            raise RuntimeError("provider failed")
        return answer(prompt, **kwargs)

    model.side_effect = sometimes_fails
    refresh_scoped_mentions([target, other], text)
    assert target.scoped_mentions is previous
    assert len(other.scoped_mentions) == 1


def test_no_qualifying_chapter_clears_previous(model):
    target = row()
    target.scoped_mentions = [{"form": "koalicja", "quote": "koalicja"}]
    refresh_scoped_mentions([target], SPAIN)
    assert target.scoped_mentions is None
    model.assert_not_called()


def test_document_counts_idempotent_and_chapter_quotes(model):
    target = row()
    session = MagicMock()
    session.query.return_value.filter.return_value.order_by.return_value.all.return_value = [target]
    for _ in range(2):
        refresh_scoped_mentions([target], TEXT)
        grouped = get_document_entities(session, 11299)
        assert grouped["orgName"][0]["count"] == 5
        assert target.mention_count == 2
        assert filter_entities_to_text(grouped, SPAIN)["orgName"] == []
        chapter = filter_entities_to_text(grouped, YEMEN)["orgName"][0]
        assert chapter["count"] == 5
        assert {"Koalicja", "koalicji"} <= set(chapter["chapter_variants"])
        assert grouped["orgName"][0]["count"] == 5


def test_scoped_only_filter_and_markdown_whitespace_case():
    item = {"text": NAME, "count": 3, "variants": [VARIANT], "scoped_mentions": [
        {"form": "Koalicja", "quote": "Koalicja początkowo ogłosiła"},
    ]}
    result = filter_entities_to_text({"orgName": [item]}, "**KOALICJA**\n początkowo  ogłosiła.")
    assert result["orgName"][0]["count"] == 1
    assert result["orgName"][0]["chapter_variants"] == ["Koalicja"]


def test_scoped_mention_inside_regex_span_not_counted_twice():
    item = {"text": NAME, "count": 2, "variants": ["koalicji saudyjskiej"], "scoped_mentions": [
        {"form": "koalicji", "quote": "koalicji saudyjskiej"},
    ]}
    result = filter_entities_to_text({"orgName": [item]}, "naloty koalicji saudyjskiej")
    assert result["orgName"][0]["count"] == 1


def test_merge_drops_scoped_evidence_without_promoting_counts_or_variants():
    source, target = row(), row("Koalicja Inna")
    source.scoped_mentions = target.scoped_mentions = [{"form": "koalicja", "quote": "koalicja"}]
    merge_document_entities(source, target)
    assert target.scoped_mentions is None
    assert target.mention_count == 4
    assert "koalicja" not in target.variants


def test_quote_at_chapter_edge_does_not_match_nearby_full_name(model):
    target = row("Koalicja Nowa")
    text = "Koalicja działa. Koalicja Nowa."
    refresh_scoped_mentions([target], text)
    grouped = {"orgName": [{"text": target.entity_text, "variants": target.variants,
                            "count": 2, "scoped_mentions": target.scoped_mentions}]}
    assert filter_entities_to_text(grouped, text)["orgName"][0]["count"] == 2


@pytest.mark.parametrize("fail", [False, True])
def test_refresh_runs_after_replays_and_keeps_old_derived_evidence(model, fail):
    from library.entity_service import refresh_document_entities
    from test_entity_service import _session_with_exclusions

    session = _session_with_exclusions([])
    session.get.return_value.title = "Jemen"
    previous = row("Koalicja Nowa", source="ner")
    previous.scoped_mentions = [{"form": "Koalicja", "quote": "poprzednia Koalicja"}]
    manual = row()
    session.query.return_value.filter.return_value.all.return_value = [manual]
    execute_original = session.execute.side_effect
    replayed = []

    def execute(statement, *args, **kwargs):
        result = execute_original(statement, *args, **kwargs)
        if "FROM document_entities" in str(statement):
            if "document_entities.source !=" in str(statement):
                result.scalars.return_value.all.return_value = [previous]
            else:
                assert replayed
                result.scalars.return_value.all.return_value = [*session.add_all.call_args.args[0], manual]
        return result

    session.execute.side_effect = execute
    if fail:
        model.side_effect = RuntimeError("provider unavailable")
    with patch("library.entity_service.extract_entities", return_value=[
        {"text": "Koalicja Nowa", "lemma": "Koalicja Nowa", "label": "orgName"},
    ]), patch("library.entity_service.resolve_or_create", return_value=(None, None)), patch(
        "library.entity_overrides.replay_entity_relevance_decisions", side_effect=lambda *args: replayed.append(True),
    ):
        rows = refresh_document_entities(session, 11299, "Koalicja Nowa. Koalicja działa.\n## Jemen\n" + YEMEN)
    derived = next(r for r in rows if r.entity_text == "Koalicja Nowa")
    if fail:
        assert derived.scoped_mentions == previous.scoped_mentions
    else:
        assert len(derived.scoped_mentions) == 1
        assert len(manual.scoped_mentions) == 3
    assert manual.mention_count == 2
    assert manual.variants == [VARIANT, "koalicji saudyjskiej"]
