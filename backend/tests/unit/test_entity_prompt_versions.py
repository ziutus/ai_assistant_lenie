"""Compare rendered requests with the gateway messages captured before migration."""

import datetime
import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library import prompt_templates

CASES = {
    "capital_metonymy": (
        "_ask_model",
        "ner_capital_metonymy",
        ({"context": "W [[Paryżu]] pada."}, "model", 7),
        '{"odpowiedz":"miejsce"}',
    ),
    "country_abbreviations": (
        "_classify",
        "ner_country_abbreviation_verification",
        ([{"abbreviation": "RP", "country": "Polska", "context": ["[[RP]]"]}], "Tytuł", 7, "model"),
        "{}",
    ),
    "country_institution_context": (
        "_verify",
        "ner_institution_country",
        ([{"number": 1, "institution": "rząd", "named": False, "context": "[[rząd]]"}], ["Polska"], "Rozdział", 7),
        '{"mentions":[{"number":1,"country":"Polska","confidence":"high","rationale":""}]}',
    ),
    "generic_geo_heads": (
        "_classify_batch",
        "ner_generic_geo_head_verification",
        ([{"word": "cieśnina", "feature": "Cieśnina Ormuz", "context": ["[[cieśnina]]"]}], "Tytuł", 7, "model"),
        "{}",
    ),
    "state_descriptor_countries": (
        "_classify_batch",
        "ner_state_descriptor_verification",
        (
            [
                {
                    "descriptor": "królestwo",
                    "country": "Maroko",
                    "other_countries": ["Polska"],
                    "context": ["[[królestwo]]"],
                }
            ],
            "Tytuł",
            7,
            "model",
        ),
        "{}",
    ),
    "place_context_classifier": (
        "_classify_batch",
        "ner_place_context_verification",
        (
            [{"entity_text": "Kuba", "surfaces": ["Kubie"], "context": ["[[Kubie]]"], "following": "dalej"}],
            "Tytuł",
            7,
            "model",
        ),
        "{}",
    ),
    "person_context_classifier": (
        "_classify_batch",
        "ner_person_context_verification",
        ([{"entity_text": "Nowak", "context": ["[[Nowak]]"]}], "Tytuł", 7, "model"),
        "{}",
    ),
    "person_title_mentions": (
        "_verify",
        "ner_person_title",
        ({"heading": "Rozdział", "mentions": [{"form": "król", "context": "[[król]]"}]}, ["Jan Nowak"], "Tytuł", 7),
        '{"mentions":[{"number":1,"person":"Jan Nowak","confidence":"high"}]}',
    ),
    "article_tagging": (
        "confirm_person_with_llm",
        "place_candidate_selection",
        (
            "To Jan Nowak, król.",
            "Tytuł",
            "Jan Nowak",
            [
                {"qid": "Q1", "label": "Jan Nowak", "description": "król", "birth_year": 1900, "death_year": 1980},
                {"qid": "Q2", "label": "Jan Nowak", "description": "", "birth_year": 1950},
                {"qid": "Q3", "label": "Jan Nowak", "description": None, "death_year": 1981},
                {"qid": "Q4", "label": "Jan Nowak", "description": "malarz"},
            ],
        ),
        "Q1",
    ),
}

GOLDENS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "entity_prompt_goldens.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("module_name", CASES)
def test_builtin_request_bytes(module_name):
    name, task, args, reply = CASES[module_name]
    module = import_module("library." + module_name)
    template = prompt_templates.builtin(task, task)
    implementation = getattr(module, name)
    with (
        patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text=reply)) as ask,
        patch("library.article_tagging._tagging_model", return_value="model"),
        patch("library.config_loader.load_config", return_value={}),
    ):
        if module_name == "article_tagging":
            for text in (args[0], "Tekst bez nazwy."):
                for date in (None, datetime.date(2026, 1, 1)):
                    for periods in (None, ["1939–1945", "czasy bieżące"]):
                        implementation(text, *args[1:], reference_date=date, periods=periods, template=template)
        else:
            implementation(*args, template)
            if module_name == "place_context_classifier":
                candidate = {key: value for key, value in args[0][0].items() if key != "following"}
                implementation([candidate], *args[1:], template)
    for call, golden in zip(ask.call_args_list, GOLDENS[task], strict=True):
        assert call.args[0].encode("utf-8") == golden["user"].encode("utf-8")
        system = call.kwargs.get("system_prompt")
        if golden["system"] is None:
            assert system is None
        else:
            assert system.encode("utf-8") == golden["system"].encode("utf-8")
        assert call.kwargs["prompt_version"] == f"{task}-builtin"


@pytest.mark.parametrize("task", prompt_templates.ENTITY_CONTEXT_TASKS)
def test_preview_samples_validate_builtin_and_reject_unknown_variables(task):
    template = prompt_templates.builtin(task, task)
    prompt_templates.validate(task, task, template.system, template.user)
    with pytest.raises(prompt_templates.TemplateInvalid):
        prompt_templates.validate(task, task, template.system, "{{ unknown }}")


def test_split_retry_reuses_one_active_template_and_stamps_verdicts():
    from library import place_context_classifier as classifier

    task = classifier.TASK
    active = prompt_templates.ResolvedTemplate(4, f"{task}-v4", "Edited rubric", "{{ items }}")
    groups = {name: {"surface": name} for name in ("Warszawa", "Kraków")}
    reply = json.dumps({"results": [{"id": 0, "class": "place", "confidence": "high"}]})
    with (
        patch.object(classifier, "load_active_prompt", return_value=active) as load,
        patch.object(classifier, "_model", return_value="model"),
        patch(
            "library.ai.ai_ask", side_effect=[SimpleNamespace(response_text=text) for text in ("{", reply, reply)]
        ) as ask,
    ):
        verdicts = classifier.classify_place_context_candidates("Warszawa i Kraków.", "Tytuł", groups, 7)
    load.assert_called_once_with(task, task)
    assert len(verdicts) == 2
    assert {row["prompt_version"] for row in verdicts} == {active.label}
    assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [active.label] * 3


def test_qid_fallback_records_the_rendered_version():
    from library.article_tagging import confirm_person_with_llm

    task = "place_candidate_selection"
    invalid = prompt_templates.ResolvedTemplate(5, f"{task}-v5", None, "{{ unknown }}")
    provenance = {}
    with (
        patch("library.article_tagging._tagging_model", return_value="model"),
        patch(
            "library.ai.ai_ask",
            return_value=SimpleNamespace(response_text="Q1"),
        ) as ask,
    ):
        assert (
            confirm_person_with_llm(
                "Wspomniano Jana Nowaka.",
                "Tytuł",
                "Jan Nowak",
                [{"qid": "Q1", "label": "Jan Nowak", "description": ""}],
                template=invalid,
                provenance=provenance,
            )
            == "Q1"
        )
    assert ask.call_args.kwargs["prompt_version"] == provenance["prompt_version"] == f"{task}-builtin"


def test_reused_person_link_keeps_its_label_until_human_approval():
    from library.db.models import DocumentPerson, Person
    from library.person_registry import CONFIDENCE_WIKIDATA, _link, approve_review_link

    session = MagicMock()
    session.execute.return_value.scalars.return_value.first.return_value = None
    person = Person(id=5, canonical_name="Jan Nowak")
    assert _link(session, 7, person, "Jan Nowak", CONFIDENCE_WIKIDATA, prompt_version="place_candidate_selection-v1")
    link = session.add.call_args.args[0]
    assert isinstance(link, DocumentPerson)
    assert link.prompt_version == "place_candidate_selection-v1"

    session.execute.return_value.scalars.return_value.first.return_value = link
    assert not _link(
        session, 7, person, "Jan Nowak", CONFIDENCE_WIKIDATA, prompt_version="place_candidate_selection-v2"
    )
    assert link.prompt_version == "place_candidate_selection-v1"
    approve_review_link(session, link)
    assert link.prompt_version is None


def test_abbreviation_audit_keeps_verdict_and_tag_producers_separate():
    from library.article_tagging import extract_countries_hybrid
    from library.country_gazetteer import country_tag_for
    from library.document_prompt_provenance import add_country_tag_versions

    tag = country_tag_for("Demokratyczna Republika Konga")
    slug = tag[5:]
    verdict_version = "ner_country_abbreviation_verification-v4"
    abbreviations = {
        abbreviation: {"country": "Demokratyczna Republika Konga", "count": 1, "prompt_version": verdict_version}
        for abbreviation in ("DRK", "DRC")
    }
    for gazetteer_version in (None, "infrastructure_relevance-v3"):
        audit = {}

        def gazetteer(_text, _title, audit):
            if gazetteer_version is None:
                return []
            audit["decisions"].append(
                {
                    "slug": slug,
                    "mention_count": 1,
                    "snippets": [],
                    "decision": "llm_confirmed",
                    "llm_confirmed": True,
                    "prompt_version": gazetteer_version,
                }
            )
            return [tag]

        with (
            patch("library.article_tagging._extract_countries_from_gazetteer", side_effect=gazetteer),
            patch("library.country_abbreviations.confirmed_country_abbreviations", return_value=abbreviations),
        ):
            assert extract_countries_hybrid("DRK i DRC", "", audit) == [tag]
        assert audit["decisions"][0]["prompt_version"] == verdict_version
        doc = SimpleNamespace(chunk_prompt_versions=None)
        add_country_tag_versions(doc, audit, [slug])
        assert doc.chunk_prompt_versions == {"tagging": {tag: gazetteer_version or verdict_version}}
