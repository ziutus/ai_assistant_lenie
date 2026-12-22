"""Organization verification requests captured before the template migration."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from library import (
    common_word_media,
    org_ambiguous_words,
    org_bare_heads,
    org_context_classifier,
    org_descriptors,
    org_person_classifier,
    org_short_names,
    organization_registry,
    prompt_templates,
)

GOLDENS = json.loads(
    (Path(__file__).parents[1] / "fixtures/organization_prompt_goldens.json").read_text(encoding="utf-8")
)
MEDIA_BATCH = common_word_media._classify_batch
MODULES = {module.TASK: module for module in (
    common_word_media, org_ambiguous_words, org_bare_heads, org_context_classifier,
    org_descriptors, org_person_classifier, org_short_names, organization_registry,
)}


@pytest.mark.parametrize("case", GOLDENS, ids=[row["task"] for row in GOLDENS])
def test_builtin_request_bytes(monkeypatch, case):
    task, data = case["task"], case["input"]
    module = MODULES[task]
    template = prompt_templates.builtin(task, task)
    monkeypatch.setattr(module, "load_active_prompt", lambda *_: template)
    monkeypatch.setattr(module, "load_config", lambda: {}, raising=False)
    ask = Mock(return_value=SimpleNamespace(response_text="{}"))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    title = data.get("title", "")
    if module is common_word_media:
        MEDIA_BATCH(data["batch"], title, 1, "test", template)
    elif module is org_ambiguous_words:
        monkeypatch.setattr(module, "decision_models", lambda _: [])
        ask.return_value.response_text = '{"odpowiedz":"zwykly_rzeczownik"}'
        module._verify(data["state"], data["state"]["title"], 1, {}, template)
    elif module is org_bare_heads:
        batch = data["batch"]
        ask.return_value.response_text = json.dumps({"mentions": [
            {"number": i, "refers": False, "confidence": "high"}
            for i, _ in enumerate(batch["mentions"], 1)
        ]})
        module._verify(batch, title, 1, template)
    elif module in (org_context_classifier, org_person_classifier):
        batch = [{"entity_text": item["candidate"], "context": item["context"]} for item in data["items"]]
        module._classify_batch(batch, title, 1, "test", template)
    elif module in (org_descriptors, org_short_names):
        candidate = {**data["candidate"], "targets": [("orgName", name) for name in data["names"]]}
        module._verify(candidate, title, 1, template)
    else:
        one = SimpleNamespace(id=13, canonical_name="Organizacja")
        two = SimpleNamespace(id=14, canonical_name="Alternatywa")
        candidates = [
            SimpleNamespace(id=3, organization=one, context_hint="pierwszy kontekst"),
            SimpleNamespace(id=4, organization=two, context_hint=None),
        ]
        monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "test")
        ask.return_value.response_text = "3"
        evidence = {}
        assert module.select_ambiguous_alias_candidate_with_llm(
            data["snippets"][0], title, data["alias"], candidates, data["extra_context"], evidence=evidence,
        ) is one
        assert evidence == {
            "kind": "organization_alias", "form": "RSF", "organization_id": 13, "prompt_version": template.label,
        }

    ask.assert_called_once()
    assert ask.call_args.args[0].encode("utf-8") == case["user"].encode("utf-8")
    system = ask.call_args.kwargs.get("system_prompt")
    assert (system.encode("utf-8") if system is not None else None) == (
        case["system"].encode("utf-8") if case["system"] is not None else None
    )
    assert ask.call_args.kwargs["prompt_version"] == template.label


@pytest.mark.parametrize("module", [org_context_classifier, org_person_classifier])
def test_split_and_confirmation_use_one_template(monkeypatch, module):
    task = module.TASK
    active = prompt_templates.ResolvedTemplate(15, f"{task}-v4", "System", "{{ items }}")
    load = Mock(return_value=active)
    monkeypatch.setattr(module, "load_active_prompt", load)
    predicted_class = module.COMMON_NOUN if module is org_context_classifier else module.PERSON

    def reply(user, **kwargs):
        assert kwargs["prompt_version"] == active.label
        assert kwargs["system_prompt"] == "System"
        items = json.loads(user)
        if len(items) > 1:
            return SimpleNamespace(response_text="{")
        return SimpleNamespace(response_text=json.dumps({"results": [
            {"id": 0, "class": predicted_class, "confidence": "high", "rationale": "test"},
        ]}))

    ask = Mock(side_effect=reply)
    monkeypatch.setattr("library.ai.ai_ask", ask)
    results = module.classify_candidates(
        [{"entity_text": name, "context": "tekst"} for name in ("Pierwszy", "Drugi")], "T", 1, "test",
    )
    load.assert_called_once_with(task, task)
    assert ask.call_count == 6
    assert all(row["dropped"] and row["prompt_version"] == row["confirmation_prompt_version"] == active.label
               for row in results)


def test_typed_verdict_and_chat_fallback_have_separate_attribution(monkeypatch):
    module = org_ambiguous_words
    task = module.TASK
    monkeypatch.setattr(module, "decision_models", lambda _: ["typed"])
    choose = Mock(side_effect=[("po", {"confidence": 0.9}), RuntimeError("unavailable")])
    monkeypatch.setattr(module.fabryka_client, "choose_openrouter", choose)
    ask = Mock(return_value=SimpleNamespace(response_text='{"odpowiedz":"partia_platforma_obywatelska"}'))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    invalid = prompt_templates.ResolvedTemplate(15, f"{task}-v4", "System", "{{ unknown }}")
    mention = {"context": "[[Platforma]]"}

    assert module._verify(mention, "T", 1, {}, invalid) == (True, None)
    ask.assert_not_called()
    assert module._verify(mention, "T", 1, {}, invalid) == (True, f"{task}-builtin")
    assert ask.call_args.kwargs["prompt_version"] == f"{task}-builtin"
