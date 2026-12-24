"""Regression tests for the final import, private workflow and provider prompt migration."""

import csv
import io
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from alembic.script import ScriptDirectory

from library import ai, prompt_templates as pt, review_prompt_provenance as provenance

_FIXTURES = json.loads((Path(__file__).parents[1] / "fixtures" / "prompt_batches_26_32.json").read_text(
    encoding="utf-8"
))


@pytest.mark.parametrize("task", _FIXTURES)
def test_builtin_renders_the_previous_request_byte_for_byte(task):
    template = pt.builtin(task, task)
    pt.validate(task, task, template.system, template.user)
    for example in _FIXTURES[task]:
        rendered = pt.render_document_analysis_prompt(task, template, **example["variables"])
        assert rendered.system == example["system"]
        assert rendered.user.encode("utf-8") == example["user"].encode("utf-8")


def test_migration_is_in_the_single_head_chain():
    scripts = ScriptDirectory(str(Path(__file__).parents[2] / "alembic"))
    assert scripts.get_current_head()  # raises when there is more than one head
    assert scripts.get_revision("d3914f78ab25").down_revision == "bf20a6c379d1"

def test_titan_request_keeps_wrapper_and_caller_labels(monkeypatch):
    from library.api.aws import bedrock_ask

    example = _FIXTURES["bedrock_titan_wrapper"][0]
    monkeypatch.setattr(pt, "load_active_prompt", pt.builtin)
    usage = Mock()
    monkeypatch.setattr(ai, "_record_usage", usage)
    client = Mock()
    client.invoke_model.return_value = {
        "body": io.BytesIO(b'{"results":[{"outputText":"Example answer"}]}'),
        "ResponseMetadata": {"HTTPHeaders": {
            "x-amzn-bedrock-input-token-count": "12", "x-amzn-bedrock-output-token-count": "2",
        }},
    }
    monkeypatch.setattr(bedrock_ask.boto3, "Session", Mock(return_value=Mock(client=Mock(return_value=client))))
    response = ai.ai_ask(example["variables"]["query"], "amazon.titan-tg1-large", store_payload=False,
                         prompt_version="legacy_rag_direct-v2")
    wire = json.loads(client.invoke_model.call_args.kwargs["body"])
    assert wire["inputText"] == example["user"]
    assert response.response_text == "Example answer"
    usage.assert_called_once()
    assert usage.call_args.kwargs["prompt_version"] == "legacy_rag_direct-v2"
    assert usage.call_args.kwargs["prompt_dependencies"] == {"bedrock_titan_wrapper": "bedrock_titan_wrapper-builtin"}
    assert usage.call_args.kwargs["payload"] is None


def test_whatsapp_retries_are_private_and_incremental_versions_are_preserved(monkeypatch):
    from imports import whatsapp_neighbor_profiles as importer

    task = "whatsapp_profile_extract"
    example = _FIXTURES[task][0]
    ask = Mock(side_effect=[SimpleNamespace(response_text=""), SimpleNamespace(response_text='{"dzieci": null}')])
    monkeypatch.setattr(ai, "ai_ask", ask)
    profile, version = importer.extract_or_update_profile(
        example["variables"]["sender_name"], example["variables"]["corpus_text"], None, "test-model",
        pt.builtin(task, task),
    )
    assert version == "whatsapp_profile_extract-builtin"
    assert len(ask.call_args_list) == 2
    for call in ask.call_args_list:
        assert call.args == (example["user"],)
        assert call.kwargs["system_prompt"] == example["system"]
        assert call.kwargs["prompt_version"] == version
        assert call.kwargs["store_payload"] is False
    old = {"group": "other", "chunk": 1, "prompt_version": "whatsapp_profile_extract-v1"}
    stage = {"group": "example", "chunk": 1, "prompt_version": version}
    contact = SimpleNamespace(whatsapp_profile={"profile_prompt_history": [old]})
    importer.update_whatsapp_profile(
        contact, "example", "Synthetic", profile, ["Temat"],
        {"message_count": 1, "first_date": "01.01.2000", "last_date": "01.01.2000"},
        "01.01.2000, 10:00", extraction_stages=[stage], suggestions_version="whatsapp_profile_suggestions-v2",
        merged_existing_profile=True,
    )
    assert contact.whatsapp_profile["profile_prompt_history"] == [old, stage]
    assert contact.whatsapp_profile["suggestions_prompt_version"] == "whatsapp_profile_suggestions-v2"


def test_private_previews_use_no_document_or_image(monkeypatch):
    from flask import Flask, g
    from library import prompt_template_routes as routes

    monkeypatch.setattr(routes, "get_scoped_session", Mock(side_effect=AssertionError("unexpected data access")))
    app = Flask(__name__)
    app.register_blueprint(routes.bp)

    @app.before_request
    def principal():
        g.auth = SimpleNamespace(kind="user", user_id=1)

    task = "contact_photo_description"
    template = pt.builtin(task, task)
    response = app.test_client().post("/prompt_templates/preview", json={
        "task": task, "variant": task, "system_template": template.system, "user_template": template.user,
        "document_id": 123, "photo_id": "unused",
    })
    assert response.status_code == 200
    assert response.json == {"attachment": {"role": "user", "media_types": ["image/jpeg"]},
                             "system": template.system, "user": template.user}


def test_manual_address_and_organization_edits_clear_only_the_changed_field(monkeypatch):
    from itsdangerous import Signer
    from library.db.models import Address, Organization

    monkeypatch.setattr(provenance, "_signer", lambda *_args, **_kwargs: Signer("test-only-key"))
    proposed = {"city": "Miasto", "building_number": "5"}
    version = "address_parse-v2"
    scope = ["address_parse"]
    tokens = provenance.sign_fields(None, scope, proposed, dict.fromkeys(proposed, version))
    edited = {**proposed, "building_number": "7"}
    address = Address(**edited)
    provenance.remember(address, provenance.accepted_versions(None, scope, edited, tokens))
    assert address.review_prompt_versions == {"city": version}
    address.city = "Inne Miasto"
    assert address.review_prompt_versions is None

    org = Organization(description="Opis", organization_type="company")
    provenance.remember(org, {"description": "organization_description_backfill-v1",
                              "organization_type": "organization_type_backfill-v2"})
    org.organization_type = "agency"
    assert org.review_prompt_versions == {"description": "organization_description_backfill-v1"}

def test_bedrock_image_preserves_the_direct_request_and_omits_payloads(monkeypatch):
    from library.api.aws import bedrock_ask

    task = "bedrock_image_description"
    monkeypatch.setattr(pt, "load_active_prompt", pt.builtin)
    usage = Mock()
    monkeypatch.setattr(ai, "_record_usage", usage)
    client = Mock()
    client.invoke_model.side_effect = lambda **_kwargs: {"body": io.BytesIO(
        b'{"content":[{"text":"Example"}],"usage":{"input_tokens":3,"output_tokens":2}}'
    )}
    monkeypatch.setattr(bedrock_ask.boto3, "Session", Mock(return_value=Mock(client=Mock(return_value=client))))
    for question in (None, "Synthetic override"):
        result = bedrock_ask.aws_bedrock_describe_image("fake-image-bytes", question=question)
        version = pt.override_label(task, question) if question is not None else f"{task}-builtin"
        parts = json.loads(client.invoke_model.call_args.kwargs["body"])["messages"][0]["content"]
        assert parts[0]["source"] == {"type": "base64", "media_type": "image/png", "data": "fake-image-bytes"}
        assert parts[1] == {"type": "text", "text": question or _FIXTURES[task][0]["user"]}
        assert result.prompt_version == version == usage.call_args.kwargs["prompt_version"]
        assert "payload" not in usage.call_args.kwargs


def test_benchmark_passes_its_override_to_both_transports_and_all_exports(monkeypatch, tmp_path):
    from test_code import model_identity_comparison as benchmark

    monkeypatch.setattr(ai, "_record_usage", Mock())
    openai_call, bedrock_call = Mock(return_value="A"), Mock(return_value="B")
    monkeypatch.setattr(benchmark, "ask_openai_compatible", openai_call)
    monkeypatch.setattr(benchmark, "ask_bedrock", bedrock_call)
    question = "Synthetic override"
    version = pt.override_label(benchmark.OPERATION, question)
    results = []
    for provider, call in (("openai", openai_call), ("bedrock", bedrock_call)):
        model = {"provider": provider, "model_id": "test", "display_name": "Test"}
        client = object()
        results.append(benchmark.test_model(model, {provider: client}, 1, 0, question, version))
        call.assert_called_once_with(client, "test", question)
    benchmark.analyze_results(results, question)
    benchmark.save_results(results, tmp_path, question, version, True)

    report = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert report["prompt_version"] == version and report["question_override"] is True
    assert report["question"] == question
    with next(tmp_path.glob("*.csv")).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2 and all(r["prompt_version"] == version and r["question"] == question for r in rows)
    summary = next(tmp_path.glob("*.txt")).read_text(encoding="utf-8")
    assert version in summary and question in summary

    benchmark.save_results([], tmp_path / "empty", question, version, True)
    with next((tmp_path / "empty").glob("*.csv")).open(encoding="utf-8", newline="") as stream:
        assert next(csv.DictReader(stream))["prompt_version"] == version


def test_footnote_fallback_retains_the_exact_prompt_on_the_applied_decision(monkeypatch):
    from imports import book_twierdza_linux_fetch_references as importer

    task = "footnote_marker_locate"
    ask = Mock(return_value=SimpleNamespace(response_text='{"found":true,"original":"Wersja 21","cleaned":"Wersja 2"}'))
    monkeypatch.setattr(importer, "ai_ask", ask)
    monkeypatch.setattr(pt, "load_active_prompt", pt.builtin)
    chapter = "# Rozdział\n\nWersja 21 weszła w życie."
    monkeypatch.setattr(importer, "detect_chapters", lambda _text: [
        {"position": 0, "char_start": 0, "char_end": len(chapter)},
    ])
    text, report = importer.strip_inline_footnote_markers(chapter, {0: [{"marker": "1", "text": "Test"}]})
    assert text == chapter.replace("Wersja 21", "Wersja 2")
    assert report[0]["marker_decisions"] == [{"marker": 1, "prompt_version": f"{task}-builtin", "accepted": True}]
    assert ask.call_args.kwargs["prompt_version"] == f"{task}-builtin"

def test_recipe_report_attribution_survives_only_unchanged_review(monkeypatch):
    from itsdangerous import Signer
    from imports import book_recipe_photos_insulinoopornosc as importer
    from library.db import engine

    monkeypatch.setattr(engine, "get_session", lambda: nullcontext(None))
    monkeypatch.setattr(provenance, "_signer", lambda *_a, **_kw: Signer("test-only-key"))
    version = "recipe_photo_match-v3"
    row = {"page": 5, "recipe_key": "soup", "method": "vision", "confidence": 0.9,
           "dish": "Example dish", "prompt_version": version}
    importer._sign_matches([row], "book")
    assert importer._verify_saved_matches({5: row}, "book") == {5: version}
    assert importer._verify_saved_matches({5: {**row, "recipe_key": "salad"}}, "book") == {}
    assert importer._verify_saved_matches({5: row}, "other book") == {}


def test_narrative_preview_rejects_an_oversized_typed_request():
    with pytest.raises(pt.TemplateInvalid, match="limit bajtów"):
        pt.validate("narrative_trial", "narrative_trial", None, "ą" * 1500)
