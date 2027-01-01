"""Verify the model messages captured before prompt batches 11–13 were migrated."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from library import ai, article_extractor, article_tagging, chunk_llm_analysis, prompt_templates, transcript_spellcheck
from library.db.models import Document
from library.document_prompt_provenance import set_output_version
from library.spellcheck_provenance import applied_version, sign_proposals

GOLDENS = json.loads((Path(__file__).parents[1] / "fixtures" / "prompt_batches_11_13.json").read_bytes())
TEXT = "Zażółć {{ żółć }}. Polska, Gdańsk."


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def ask(query, **kwargs):
        seen.append((kwargs.get("system_prompt"), query, kwargs["prompt_version"], kwargs))
        return SimpleNamespace(response_text="[]", prompt_tokens=0, completion_tokens=0, total_tokens=0)

    monkeypatch.setattr(ai, "ai_ask", ask)
    monkeypatch.setattr(prompt_templates, "load_active_prompt", prompt_templates.builtin)
    monkeypatch.setattr(article_tagging, "_tagging_model", lambda: "test")
    return seen


def _encoded(messages):
    return [[part.encode("utf-8") if part is not None else None for part in pair] for pair in messages]


@pytest.mark.parametrize(("fixture", "task", "invoke"), [
    ("speaker_extraction", "speaker_extraction", lambda: chunk_llm_analysis.extract_speaker_info(TEXT, "test")),
    ("author_extraction", "author_extraction", lambda: chunk_llm_analysis.extract_author_info(TEXT, "test")),
    ("publication_date_extraction", "publication_date_extraction",
     lambda: chunk_llm_analysis.extract_publication_date_info(TEXT, "test")),
    ("thematic_tagging", "thematic_tagging", lambda: article_tagging.tag_article_with_llm(TEXT, "Tytuł")),
    ("country_tagging", "country_tagging", lambda: article_tagging.extract_countries_with_llm(TEXT, "Tytuł")),
    ("place_relevance", "place_relevance",
     lambda: article_tagging.confirm_places_with_llm(TEXT, "Tytuł", ["Gdańsk", "Kraków"])),
    ("place_relevance_opening", "place_relevance",
     lambda: article_tagging.confirm_places_with_llm(TEXT, "Tytuł", ["Kraków"])),
    ("infrastructure_relevance", "infrastructure_relevance",
     lambda: article_tagging.extract_countries_hybrid(TEXT, "Tytuł")),
    ("infrastructure_relevance_later", "infrastructure_relevance",
     lambda: article_tagging.extract_countries_hybrid(
        "x" * article_tagging._COUNTRY_EXCERPT_CHARS + " Ukraina.", "Tytuł")),
])
def test_messages(calls, fixture, task, invoke):
    invoke()
    assert _encoded((system, user) for system, user, _, _ in calls) == _encoded(GOLDENS[fixture])
    assert [version for _, _, version, _ in calls] == [f"{task}-builtin"]


@pytest.mark.parametrize("stateful", ["0", "1"])
@pytest.mark.parametrize("arklabs_first", [False, True])
def test_article_messages_through_retry_and_provider_fallback(calls, monkeypatch, tmp_path, stateful, arklabs_first):
    monkeypatch.setenv("ARK_LABS_STATEFUL", stateful)
    assert article_extractor.process_article_with_llm_fallback(
        TEXT, 1, str(tmp_path), "", arklabs_first=arklabs_first, operation="document_prepare",
    ) is None
    assert _encoded((system, user) for system, user, _, _ in calls) == _encoded(GOLDENS["article_extraction"] * 4)
    assert [version for _, _, version, _ in calls] == ["article_extraction-builtin"] * 4
    arklabs = f"arklabs/{article_extractor.BIELIK_MODEL}"
    cloudferro = article_extractor.CLOUDFERRO_FALLBACK_MODEL
    expected_order = (arklabs, cloudferro) if arklabs_first else (cloudferro, arklabs)
    assert [kwargs["model"] for _, _, _, kwargs in calls] == [
        model for model in expected_order for _ in range(2)
    ]
    assert [kwargs["arklabs_stateful"] for _, _, _, kwargs in calls if "arklabs_stateful" in kwargs] == [stateful == "1"] * 2
    assert {kwargs["operation"] for _, _, _, kwargs in calls} == {"document_prepare"}


@pytest.mark.parametrize(("task", "variables"), [
    ("transcript_spellcheck", transcript_spellcheck.build_prompt_variables),
    ("transcript_spellcheck_reanalysis", transcript_spellcheck.build_reanalysis_prompt_variables),
])
def test_spellcheck_messages(task, variables):
    item = {"word": "koalenkiem", "context": TEXT, "chapter_title": 'Wątek "A"'}
    without_title = {**item, "chapter_title": ""}
    term = transcript_spellcheck.ChannelTerm("Koalang", "Nazwa kanału")
    samples = [variables([{**item, "previous": "koalangiem"}, without_title], [term]), variables([without_title])]
    template = prompt_templates.builtin(task, task)
    messages = [prompt_templates.render_document_analysis_prompt(task, template, **sample) for sample in samples]
    assert _encoded((message.system, message.user) for message in messages) == _encoded(GOLDENS[task])


def test_signed_spellcheck_proposal_is_bound_to_document_word_and_replacement(monkeypatch):
    monkeypatch.setattr("library.spellcheck_provenance.get_setting", lambda *_: "test-signing-key")
    label = "transcript_spellcheck_reanalysis-v3"
    proposal = {"original": "słofko", "replacement": "słówko", "prompt_version": label}
    sign_proposals(None, 1, [proposal])
    token = proposal["proposal_token"]
    assert applied_version(None, 1, "słofko", "słówko", token) == label
    assert applied_version(None, 1, "słofko", "słowo", token) is None
    assert applied_version(None, 1, "inne", "słówko", token) is None
    assert applied_version(None, 2, "słofko", "słówko", token) is None
    assert applied_version(None, 1, "słofko", "słówko", token.replace("-v3.", "-v4.")) is None


@pytest.mark.parametrize(("field", "original", "edited", "task"), [
    ("byline", "Anna Nowak", "Jan Kowalski", "author_extraction"),
    ("published_on_method", "llm", "manual", "publication_date_extraction"),
    ("text_extracted", "Pierwsze zdanie.", "Inna wersja.", "article_extraction"),
])
def test_document_edit_clears_only_the_label_for_the_replaced_value(field, original, edited, task):
    doc = Document(**{field: original})
    set_output_version(doc, task, f"{task}-v1")
    doc.chunk_prompt_versions = {**doc.chunk_prompt_versions, "tagging": {"temat": "thematic_tagging-builtin"}}
    setattr(doc, field, edited)
    assert doc.chunk_prompt_versions == {"tagging": {"temat": "thematic_tagging-builtin"}}
