"""Offline comparison/export regressions; no API, database or real model calls."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from imports import compare_org_person_models as evaluation


def dataset():
    return {"created_on": "2026-12-03", "documents": [
        {"document_id": 11316, "title": "Tytuł", "candidates": [
            {"entity_text": name, "context": "TAJNY KONTEKST"} for name in ("Dino", "Likud", "Nieznany")
        ]},
        {"document_id": 11299, "title": "Drugi", "candidates": [
            {"entity_text": "Dino", "context": "INNY KONTEKST"},
        ]},
    ]}


def test_score_per_occurrence_and_report_has_no_contexts():
    items = evaluation.occurrences(dataset())
    row = evaluation.score(items, [{"converted": True}] * 3 + [None], {"Dino": "person", "Likud": "organization"})
    assert (row["converted"], row["correct"], row["wrong"], row["missed"], row["answered"], row["failed"]) == (
        3, 1, 1, 1, 3, 1,
    )
    assert row["wrong_names"] == [{"document_id": 11316, "name": "Likud"}]
    assert row["unlabelled"] == [{"document_id": 11316, "name": "Nieznany"}]
    assert row["missed_names"] == [{"document_id": 11299, "name": "Dino"}]
    row.update(model="test", threshold=None, seconds=0, errors=[], cost="unknown")
    report = evaluation.markdown([row])
    assert "11316 | Dino | person | yes" in report
    assert "11299 | Dino | person | no" in report
    assert "KONTEKST" not in report + json.dumps(row)


def test_thresholds_share_calls_and_probability_precedence():
    choose = MagicMock(side_effect=lambda state, instructions, options, model: (
        "person", {"probabilities": {"person": 0.9}, "confidence": 0.1, "usage": {"cost": 0.02}},
    ))
    rows = evaluation.compare(dataset(), ["decision:test"], {"Dino": "person"}, [0, 0.6, 0.9, 0.95], choose=choose)
    assert choose.call_count == 4
    assert [r["converted"] for r in rows] == [4, 4, 4, 0]
    assert all(r["cost"] == pytest.approx(0.08) for r in rows)
    call = choose.call_args
    assert call.kwargs["model"] == "test"
    assert set(call.args[2]) == evaluation.classifier.VALID_CLASSES
    assert "Fragment transkrypcji (nazwy bywają przekręcone):" in call.args[0]


@pytest.mark.parametrize("answer,expected", [
    ({}, None), ({"confidence": 0.6}, 0.6),
    ({"probabilities": {"person": 0}, "confidence": 0.9}, 0),
])
def test_probability_fallback_and_missing_threshold(answer, expected):
    probability = evaluation.probability(answer, "person")
    assert probability == expected
    row = evaluation.score(evaluation.occurrences(dataset()), [
        {"selected": "person", "probability": probability},
        {"selected": "group", "probability": None}, None, None,
    ], {}, 0.95)
    assert row["converted"] == (1 if expected is None else 0)


def test_decision_one_retry_and_unknown_cost():
    items = evaluation.occurrences(dataset())[:1]
    choose = MagicMock(side_effect=[RuntimeError("private context must not appear"),
                                   ("person", {"confidence": 0.95, "usage": {"cost": 0.01}})])
    answers, costs, errors = evaluation.decision_results(items, "test", choose)
    assert choose.call_count == 2
    assert answers == [{"selected": "person", "probability": 0.95}]
    assert costs == [None, 0.01]
    assert errors == ["RuntimeError"]


def test_failed_model_continues_with_literal_versioned_draft(monkeypatch):
    from library.prompt_templates import render_document_analysis_prompt

    draft = "Nowy prompt {{ literal }}"
    expected = evaluation.evaluation_template(draft)

    def classify(candidates, title, document_id, model, *, template):
        assert template == expected
        assert render_document_analysis_prompt(evaluation.classifier.TASK, template, title=title, items="[]").system == draft
        if model == "bad":
            raise RuntimeError("TAJNY KONTEKST")
        return [{"entity_text": c["entity_text"], "dropped": True} for c in candidates]
    monkeypatch.setattr(evaluation.classifier, "classify_candidates", classify)
    rows = evaluation.compare(dataset(), ["bad", "good"], {}, [0], ask=MagicMock(), prompt=draft)
    assert rows[0]["failed"] == 4
    assert rows[0]["cost"] == "unknown"
    assert rows[1]["converted"] == 4
    assert all(r["prompt_version"] == expected.label for r in rows)
    report = evaluation.markdown(rows)
    assert "Continued with other models" in report
    assert "TAJNY KONTEKST" not in report


@pytest.mark.parametrize("amount,expected", [(0.01, 0.04), (None, "unknown")])
def test_production_two_pass_calls_and_cost(monkeypatch, amount, expected):
    monkeypatch.setattr(evaluation.classifier, "map_llm_calls", lambda fn, batches: list(map(fn, batches)))
    def ask(prompt, **kwargs):
        assert kwargs["prompt_version"] == "ner_org_person_verification-builtin"
        candidates = json.loads(prompt.split("DANE JSON:\n")[1])
        return SimpleNamespace(response_text=json.dumps({"results": [
            {"id": c["id"], "class": "person", "confidence": "high", "rationale": "Człowiek"}
            for c in candidates
        ]}), usage=SimpleNamespace(cost=SimpleNamespace(amount=amount)))
    mock = MagicMock(side_effect=ask)
    rows = evaluation.compare(dataset(), ["test"], {"Dino": "person"}, [0], ask=mock)
    assert mock.call_count == 4  # Two documents, each confirmed twice.
    assert rows[0]["converted"] == 4
    assert rows[0]["correct"] == 2
    assert rows[0]["cost"] == expected
    assert all(row["prompt_version"] == row["confirmation_prompt_version"] == "ner_org_person_verification-builtin"
               for row in rows[0]["occurrences"])


def test_repo_output_rejected_before_export(monkeypatch):
    export = MagicMock()
    monkeypatch.setattr(evaluation, "export_dataset", export)
    with pytest.raises(SystemExit):
        evaluation.main(["--export", "--documents", "11316", "--out", str(Path(__file__).parent / "private.json")])
    export.assert_not_called()


def test_other_repo_output_rejected(monkeypatch):
    external = Path(Path.cwd().anchor) / "mock-external-repository"
    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda path: path == external / ".git" or exists(path))
    with pytest.raises(ValueError, match="outside any git repository"):
        evaluation.validate_output_path(external / "output" / "private.json")


def test_export_filters_metadata_and_private_documents(monkeypatch, capsys):
    monkeypatch.setenv("LENIE_API_KEY", "fake-key")
    rows = [
        {"text": "Gidi Eisencot", "count": 2, "variants": ["Eisencot"]},
        {"text": "Siemens", "organization_description": "Firma"},
        {"text": "Likud", "organization_type": "party"},
        {"text": "Dino", "source": "manual"},
        {"text": "NATO"}, {"text": "Bez Kontekstu"},
    ]
    def get(url, params, headers, timeout):
        assert headers == {"x-api-key": "fake-key"}
        assert timeout == 60
        if url.endswith("website_get"):
            payload = {"document_type": "youtube" if params["id"] == 11316 else "obsidian_note",
                       "title": "Tytuł", "text_md": "Gidi Eisencot mówił. Siemens Likud Dino NATO."}
        else:
            assert params["id"] == 11316
            payload = {"entities": {"orgName": rows}}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
    fetch = MagicMock(side_effect=get)
    # Bypassed only inside export; any unpatched registry access would fail.
    monkeypatch.setattr("library.organization_registry.resolve_alias", MagicMock(side_effect=AssertionError("DB")))
    result = evaluation.export_dataset([11316, 11299], "http://example.invalid", get=fetch)
    assert fetch.call_count == 3
    assert len(result["documents"]) == 1
    candidates = result["documents"][0]["candidates"]
    assert [c["entity_text"] for c in candidates] == ["Gidi Eisencot"]
    assert set(candidates[0]) == {"entity_text", "context"}
    assert "Skipping document 11299" in capsys.readouterr().out


def test_output_files_contain_no_contexts(monkeypatch):
    external = Path(Path.cwd().anchor) / "mock-external-evaluation"
    source = external / "dataset.json"
    labels = external / "labels.json"
    monkeypatch.setattr(Path, "read_text", lambda path, **kwargs: (
        json.dumps(dataset()) if path == source else '{"labels": {"Dino": "person"}}'
    ))
    written = {}
    monkeypatch.setattr(Path, "write_text", lambda path, content, **kwargs: written.update({path: content}))
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: None)
    def classify(candidates, *args, **kwargs):
        return [{"entity_text": c["entity_text"], "dropped": False} for c in candidates]
    monkeypatch.setattr(evaluation.classifier, "classify_candidates", classify)
    out = external / "results"
    assert evaluation.main(["--dataset", str(source), "--models", "mock", "--out-dir", str(out),
                            "--labels", str(labels)]) == 0
    for name in ("results.json", "report.md"):
        content = written[out / name]
        assert "KONTEKST" not in content
        assert "Dino" in content
