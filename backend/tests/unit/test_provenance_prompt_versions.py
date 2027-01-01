"""Compare live request builders with requests captured before template migration."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from library import ai, entity_sense_classifier as sense, fabryka_client as fabryka, prompt_templates as pt
from library.information_provenance import analyze_source_relationships, extract_information_sources
from library.org_ambiguous_words import TASK as ORG_CHAT_TASK, _verify
from library.relation_extraction import extract_relations
from library.source_attribution import classify_undecided_with_llm
from library.source_relationship_provenance import applied_version, sign_proposals

GOLDENS = json.loads((Path(__file__).parents[1] / "fixtures/provenance_prompt_goldens.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def builtin(monkeypatch):
    monkeypatch.setattr(pt, "load_active_prompt", pt.builtin)


@pytest.mark.parametrize("route", ["basal", "decisions"])
@pytest.mark.parametrize("country", ["Salwador", None])
def test_entity_sense_typed_wire_request(monkeypatch, route, country):
    config = {"FABRYKA_API_KEY": "test", "OPENROUTER_ENABLED": True, "OPENROUTER_API_KEY": "test"}
    monkeypatch.setattr("library.config_loader.load_config", lambda: config)
    monkeypatch.setattr(sense, "_daily_calls", lambda: 0)
    events = Mock()
    monkeypatch.setattr("library.external_service_events.record_external_service_event", events)
    monkeypatch.setattr("library.llm_usage.payloads.payload_enabled", lambda: False)
    response = Mock(status_code=200, ok=True, text="{}")
    response.json.return_value = {"answers": {"sense": {"choice": "kraj", "confidence": 0.9}}}
    post = Mock(return_value=response)
    monkeypatch.setattr(fabryka.requests, "post", post)
    provider = sense.SenseProvider()
    args = ({"entity_text": "Salwador", "country": country}, "Fragment", "Tytuł", 42, config)
    result = provider.basal(*args) if route == "basal" else provider.decisions("test", *args)
    state, instructions, criteria = GOLDENS["ner_entity_sense_decision"][0 if country else 1]
    expected = {"model": fabryka.DEFAULT_MODEL if route == "basal" else "test", "state": state,
                "questions": {"sense": {"type": "choice", "instructions": instructions, "criteria": criteria}}}
    assert json.dumps(post.call_args.kwargs["json"]) == json.dumps(expected)
    assert result["prompt_version"] == events.call_args.kwargs["prompt_version"] == "ner_entity_sense_decision-builtin"


def test_org_typed_word_built_in(monkeypatch):
    config = {"OPENROUTER_ENABLED": True, "OPENROUTER_API_KEY": "test"}
    call = Mock(return_value=("po", {"confidence": 0.9}))
    monkeypatch.setattr(fabryka, "choose_openrouter", call)
    accepted, version = _verify({"context": "Fragment"}, "Tytuł", 42, config,
                                pt.builtin(ORG_CHAT_TASK, ORG_CHAT_TASK), ["typesafe/jev-1.13"], None)
    assert accepted and version == "ner_org_ambiguous_word_decision-builtin"
    assert json.dumps(call.call_args.args) == json.dumps(GOLDENS["ner_org_ambiguous_word_decision"])
    assert call.call_args.kwargs["prompt_version"] == version


def test_entity_sense_chat_built_in(monkeypatch):
    call = Mock(return_value=SimpleNamespace(response_text='{"sense":"kraj","confidence":"high","rationale":""}'))
    monkeypatch.setattr(ai, "ai_ask", call)
    result = sense.SenseProvider().llm("model", {"entity_text": "Salwador", "country": "Salwador"},
                                      "Fragment", "Tytuł", 42)
    assert [call.call_args.kwargs["system_prompt"], call.call_args.args[0]] == GOLDENS["ner_entity_sense"]
    assert call.call_args.kwargs["prompt_version"] == result["prompt_version"] == "ner_entity_sense-builtin"


@pytest.mark.parametrize("system_supported", [True, False])
@pytest.mark.parametrize("structured_output", [True, False])
def test_relations_preserve_wire_messages_and_schema(system_supported, structured_output):
    old = GOLDENS["relation_wire"]
    answers = iter([json.dumps({"relations": [old["proposal"]]}), json.dumps({"verdicts": [old["verdict"]]})])
    ask = Mock(side_effect=lambda *args, **kwargs: next(answers))
    templates = {task: pt.builtin(task, task) for task in pt.RELATION_TASKS}
    result = extract_relations(old["text"], [], "mock", ask=ask, templates=templates,
                               system_supported=system_supported, structured_output=structured_output)
    assert len(ask.call_args_list) == 2
    for task, (user, schema), call in zip(pt.RELATION_TASKS, old["calls"], ask.call_args_list, strict=True):
        system = GOLDENS[task][0]
        if system_supported:
            assert call.kwargs["system_prompt"].encode() == system.encode()
        else:
            assert "system_prompt" not in call.kwargs
            user = system + "\nDANE JSON:\n" + user
        assert call.args == (user, "mock")
        assert call.kwargs.get("response_format") == (schema if structured_output else None)
        assert call.kwargs["prompt_version"] == task + "-builtin"
    evidence = result["relations"][0]["evidence"][0]
    assert evidence["prompt_version"] == "relation_extraction-builtin"
    assert evidence["verification_prompt_version"] == "relation_verification-builtin"
    assert evidence["unverified"] is False


@pytest.mark.parametrize("task,run", [
    ("information_provenance", lambda: extract_information_sources("Fragment", "Tytuł", "model")),
    ("source_attribution", lambda: classify_undecided_with_llm("AFP", [(0, "Fragment")], "model")),
    ("source_relationship_analysis", lambda: analyze_source_relationships("Fragment", "model", ["EDF", "AFP"])),
])
def test_source_request_bytes(monkeypatch, task, run):
    call = Mock(return_value=("[]", 0))
    monkeypatch.setattr("library.chunk_llm_analysis.call_model", call)
    run()
    assert call.call_args.args[0].encode() == GOLDENS[task].encode()
    assert call.call_args.kwargs["prompt_version"] == task + "-builtin"


@pytest.mark.parametrize("task", pt.DECISION_KEYS)
def test_decision_validation_checks_instructions_criteria_and_wire_bytes(task):
    default = pt.builtin(task, task)
    pt.validate(task, task, default.system, default.user)
    with pytest.raises(pt.TemplateInvalid, match="2000"):
        pt.validate(task, task, "a" * 2001, default.user)
    with pytest.raises(pt.TemplateInvalid, match="6000 bytes"):
        pt.validate(task, task, "ą" * 1100, default.user)
    with pytest.raises(pt.TemplateInvalid, match="klucze"):
        pt.validate(task, task, default.system, '{"other":"unrecognized option"}')


def test_only_the_exact_source_relationship_can_keep_its_provenance(monkeypatch):
    monkeypatch.setattr("library.spellcheck_provenance.get_setting", lambda session, key: "test-key")
    session = Mock()
    proposal = {"subject": "EDF", "predicate": "issued_statement", "object": "AFP",
                "evidence_excerpt": "EDF poinformowała, podaje AFP", "confidence": 95,
                "prompt_version": "source_relationship_analysis-v3"}
    sign_proposals(session, 42, [proposal])
    assert applied_version(session, 42, proposal) == proposal["prompt_version"]
    assert applied_version(session, 41, proposal) is None
    assert applied_version(session, 42, {**proposal, "confidence": 96}) is None
    assert applied_version(session, 42, {**proposal, "prompt_version": "source_relationship_analysis-v4"}) is None


def test_source_relationship_review_persists_only_unchanged_approval(monkeypatch):
    from flask import Flask

    from library import chunk_review_routes

    evidence = "EDF poinformowała, podaje AFP"
    chunk = SimpleNamespace(id=42, run_id=7, corrected_text=evidence, original_text=None)
    run = SimpleNamespace(document_id=10)
    db = Mock()
    db.get.side_effect = [chunk, run] * 4
    db.scalar.return_value = None
    monkeypatch.setattr(chunk_review_routes, "get_scoped_session", lambda: db)
    monkeypatch.setattr("library.spellcheck_provenance.get_setting", lambda session, key: "test-key")
    app = Flask(__name__)
    app.register_blueprint(chunk_review_routes.bp)
    client = app.test_client()
    relation = {"subject": "EDF", "predicate": "issued_statement", "object": "AFP",
                "evidence_excerpt": evidence, "confidence": 95, "prompt_version": "source_relationship_analysis-v3"}
    sign_proposals(db, chunk.id, [relation])
    url = f"/chunk/{chunk.id}/source_relationships"
    assert client.post(url, json={"decision": "approved", "relation": relation}).status_code == 200
    approved = db.add.call_args.args[0]
    assert approved.prompt_version == relation["prompt_version"]
    assert client.post(url, json={"decision": "approved", "relation": {**relation, "confidence": 96}}).status_code == 200
    assert db.add.call_args.args[0].prompt_version is None
    db.scalar.return_value = approved
    assert client.post(url, json={"decision": "rejected", "relation": relation}).status_code == 200
    assert approved.prompt_version is None
    assert client.post(url, json={"decision": "approved", "relation": relation}).status_code == 200
    assert approved.prompt_version is None
