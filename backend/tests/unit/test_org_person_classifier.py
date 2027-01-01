"""Regression: doc #11316, a human stored as a bare organization."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from library import org_person_classifier as classifier

TEXT = (
    "Przypomnijmy, że przywódca bloku opozycyjnego, czyli Gidi Eisencot, były szef sztabu, "
    "powiedział, że w nadchodzących dniach będzie kontynuował wysiłki na rzecz rozszerzenia koalicji."
)


def group(name="Gidi Eisencot", **kwargs):
    return {("orgName", name): {"count": 1, "variants": [name], **kwargs}}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(classifier, "load_config", lambda: {
        "OPENROUTER_ENABLED": True, "OPENROUTER_API_KEY": "unit-test-key",
    })
    monkeypatch.setattr(classifier, "map_llm_calls", lambda fn, batches: list(map(fn, batches)))
    monkeypatch.setattr("library.organization_registry.resolve_alias", lambda *args: None)


def answer(kind="person", confidence="high", index=0):
    return SimpleNamespace(response_text=json.dumps({"results": [
        {"id": index, "class": kind, "confidence": confidence, "rationale": "Były szef sztabu powiedział."},
    ]}))


def test_bare_organization_is_confirmed(monkeypatch):
    monkeypatch.setattr("library.organization_registry.resolve_alias", lambda *args: SimpleNamespace(
        organization_type=None, description="",
    ))
    ask = MagicMock(return_value=answer())
    monkeypatch.setattr("library.ai.ai_ask", ask)
    results = classifier.classify_org_person_candidates(None, TEXT, "Izrael", group(), 11316, document_type="youtube")
    assert len(results) == 1 and results[0]["dropped"]
    assert ask.call_count == 2
    for call in ask.call_args_list:
        assert call.kwargs["document_id"] == 11316
        assert call.kwargs["operation"] == "ner_org_person_verification"
        assert call.kwargs["response_format"]["json_schema"]["strict"]


@pytest.mark.parametrize("field", ["organization_type", "description"])
def test_curated_variant_is_protected(monkeypatch, field):
    org = SimpleNamespace(organization_type=None, description=None)
    setattr(org, field, "curated")
    monkeypatch.setattr("library.organization_registry.resolve_alias", lambda s, n: org if n == "Eisencot" else None)
    groups = group()
    groups[("orgName", "Gidi Eisencot")]["variants"].append("Eisencot")
    assert classifier._candidate_payloads(None, TEXT, groups) == []


@pytest.mark.parametrize("name", ["NATO", "Gidi eisencot", "Raz Dwa Trzy Cztery", "Gidi2"])
def test_invalid_names(name):
    assert classifier._candidate_payloads(None, name, group(name)) == []


@pytest.mark.parametrize("flags", [{"manual": True}, {"source": "manual"}, {"pseudonym": True}])
def test_manual_and_pseudonym(flags):
    assert classifier._candidate_payloads(None, TEXT, group(**flags)) == []


def test_no_context():
    assert classifier._candidate_payloads(None, "Brak wzmianki.", group()) == []


def test_lookup_failure(monkeypatch):
    monkeypatch.setattr("library.organization_registry.resolve_alias", MagicMock(side_effect=RuntimeError("lookup")))
    assert classifier._candidate_payloads(None, TEXT, group()) == []


@pytest.mark.parametrize("second", [answer("uncertain"), answer(confidence="medium"), RuntimeError("offline")])
def test_unconfirmed_second_pass(monkeypatch, second):
    monkeypatch.setattr("library.ai.ai_ask", MagicMock(side_effect=[answer(), second]))
    results = classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type="youtube")
    assert len(results) == 1 and not results[0]["dropped"]


@pytest.mark.parametrize(("second", "dropped"), [("phrase", True), ("person", False), ("organization", False)])
def test_phrase_requires_same_high_verdict(monkeypatch, second, dropped):
    calls = iter(["phrase", second])

    def classify(candidates, *_args):
        verdict = next(calls)
        return [{
            **candidates[0], "predicted_class": verdict, "confidence": "high", "rationale": "",
            "dropped": verdict in {"person", "phrase"}, "prompt_version": "test-version",
        }]

    monkeypatch.setattr(classifier, "_classify_all", classify)
    result = classifier.classify_candidates([{"entity_text": "Policji Myśli"}], "", 11423, "test-model", template=object())
    assert result[0]["dropped"] is dropped
    assert result[0]["confirmation_prompt_version"] == "test-version"


def test_model_failure(monkeypatch):
    monkeypatch.setattr("library.ai.ai_ask", MagicMock(side_effect=RuntimeError("offline")))
    assert classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type="youtube") == []


def test_invalid_json_splits(monkeypatch):
    ask = MagicMock(side_effect=[SimpleNamespace(response_text="{"), answer(), answer()])
    monkeypatch.setattr("library.ai.ai_ask", ask)
    candidates = [{"entity_text": name, "context": TEXT} for name in ["Gidi Eisencot", "Eisencot"]]
    from library.prompt_templates import builtin

    template = builtin(classifier.TASK, classifier.TASK)
    results = classifier._classify_with_split(candidates, "", 11316, "test", template)
    assert len(results) == 2 and ask.call_count == 3


def test_confirmation_changes_batch_order(monkeypatch):
    orders = []
    def classify(candidates, *args):
        orders.append([c["entity_text"] for c in candidates])
        return [{**c, "dropped": True, "predicted_class": "person", "rationale": ""} for c in candidates]
    monkeypatch.setattr(classifier, "_classify_all", classify)
    candidates = [{"entity_text": str(i)} for i in range(12)]
    assert all(r["dropped"] for r in classifier.classify_candidates(candidates, "", None, "test"))
    assert orders[0] != orders[1] and set(orders[0]) == set(orders[1])


@pytest.mark.parametrize("payload", [{"results": [{"id": 0}]}, [], {"results": "bad"}])
def test_malformed_verdict(monkeypatch, payload):
    monkeypatch.setattr("library.ai.ai_ask", lambda *a, **k: SimpleNamespace(response_text=json.dumps(payload)))
    assert classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type="youtube") == []


@pytest.mark.parametrize("extra_id", [-1, 1, 99])
def test_out_of_range_ids_do_not_discard_valid_verdict(monkeypatch, extra_id):
    payload = json.loads(answer().response_text)
    payload["results"].extend(json.loads(answer(index=extra_id).response_text)["results"])
    monkeypatch.setattr("library.ai.ai_ask", lambda *a, **k: SimpleNamespace(response_text=json.dumps(payload)))
    results = classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type="youtube")
    assert len(results) == 1
    assert results[0]["entity_text"] == "Gidi Eisencot"
    assert results[0]["dropped"] is True


@pytest.mark.parametrize("extra", [
    {"id": 99},
    {"id": 99, "class": "person", "confidence": "high", "rationale": None},
    *[json.loads(answer(index=index).response_text)["results"][0] for index in (0, 99)],
])
def test_extra_ids_still_reject_malformed_or_duplicate_entries(monkeypatch, extra):
    payload = json.loads(answer().response_text)
    payload["results"].extend(json.loads(answer(index=99).response_text)["results"])
    payload["results"].append(extra)
    monkeypatch.setattr("library.ai.ai_ask", lambda *a, **k: SimpleNamespace(response_text=json.dumps(payload)))
    assert classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type="youtube") == []


@pytest.mark.parametrize("config,expected", [
    ({}, "openrouter/google/gemma-4-31b-it"),
    ({"NER_CONTEXT_MODEL": "bielik"}, "openrouter/google/gemma-4-31b-it"),
    ({"NER_ORG_PERSON_MODEL": ""}, "openrouter/google/gemma-4-31b-it"),
    ({"NER_ORG_PERSON_MODEL": "openrouter/custom"}, "openrouter/custom"),
])
def test_model_config(monkeypatch, config, expected):
    monkeypatch.setattr(classifier, "load_config", lambda: config)
    assert classifier._model() == expected


@pytest.mark.parametrize("document_type", [None, "", "obsidian_note", "note", "private", "future_type"])
def test_private_unknown_types_make_no_call(monkeypatch, document_type):
    ask = MagicMock(side_effect=AssertionError("private content must not leave the document"))
    config = MagicMock(side_effect=AssertionError("no configuration needed for private documents"))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    monkeypatch.setattr(classifier, "load_config", config)
    assert classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type) == []
    ask.assert_not_called()
    config.assert_not_called()


@pytest.mark.parametrize("enabled,key", [
    (False, "key"), ("false", "key"), ("0", "key"), ("off", "key"),
    ("no", "key"), (None, "key"), (True, None), (True, ""),
])
def test_disabled_openrouter_makes_no_call(monkeypatch, enabled, key):
    monkeypatch.setattr(classifier, "load_config", lambda: {
        "OPENROUTER_ENABLED": enabled, "OPENROUTER_API_KEY": key,
    })
    ask = MagicMock(side_effect=AssertionError("no provider fallback"))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    assert classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, "youtube") == []
    ask.assert_not_called()


@pytest.mark.parametrize("document_type", ["youtube", "movie", "webpage", "link", SimpleNamespace(name="youtube")])
def test_public_types_use_openrouter(monkeypatch, document_type):
    ask = MagicMock(return_value=answer())
    monkeypatch.setattr("library.ai.ai_ask", ask)
    results = classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, document_type)
    assert results[0]["dropped"] is True
    assert ask.call_count == 2
    assert ask.call_args.kwargs["model"] == "openrouter/google/gemma-4-31b-it"
    assert ask.call_args.kwargs["max_token_count"] == 2000


@pytest.mark.parametrize("kind", ["organization", "place", "group", "thing", "uncertain"])
def test_non_person_high_does_not_convert(monkeypatch, kind):
    ask = MagicMock(return_value=answer(kind))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    results = classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, "youtube")
    assert results[0]["predicted_class"] == kind
    assert results[0]["dropped"] is False
    assert ask.call_count == 1


@pytest.mark.parametrize("fence", ["```json", "```"])
def test_fenced_json(monkeypatch, fence):
    wrapped = SimpleNamespace(response_text=f"{fence}\n{answer().response_text}\n```")
    monkeypatch.setattr("library.ai.ai_ask", MagicMock(return_value=wrapped))
    results = classifier.classify_org_person_candidates(None, TEXT, "", group(), 11316, "youtube")
    assert results[0]["dropped"] is True


def test_evaluation_counts_every_non_person_conversion_as_harmful():
    from imports.evaluate_org_person import load_cases, score

    _, cases = load_cases()
    assert len(cases) == 28
    assert all(case["expected"] in classifier.VALID_CLASSES for case in cases)
    results = [{**case, "predicted": "person", "confidence": "high", "dropped": True} for case in cases]
    summary = score(results)
    assert summary["harmful_conversions"] == sum(case["expected"] != "person" for case in cases)
    assert {"Republikanów", "Cioto Gram", "Messi", "Kretesem"} <= set(summary["harmful"])
