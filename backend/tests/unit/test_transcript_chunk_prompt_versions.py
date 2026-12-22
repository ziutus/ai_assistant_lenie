"""Request bytes captured from the pre-migration chunk analysis and stored provenance."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock

import pytest
from flask import Flask

from library import ai, chunk_llm_analysis as llm, chunk_review_routes as routes, prompt_templates as templates
from library.db.models import Document, DocumentAnalysisRun, DocumentChunk, DocumentTopicSection

GOLDENS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "transcript_chunk_prompt_goldens.json").read_text(encoding="utf-8")
)
PASSES = {
    templates.TASK_CHUNK_COMBINED: llm.analyze_combined_transcript_chunk,
    templates.TASK_CHUNK_REWRITE: llm.rewrite_chunk_text,
    templates.TASK_CHUNK_SUMMARY: llm.summarize_chunk_text,
    templates.TASK_CHUNK_SEMANTIC: llm.analyze_chunk_semantic,
}


@pytest.mark.parametrize("case", GOLDENS, ids=[case["operation"] for case in GOLDENS])
def test_builtin_request_is_byte_identical(monkeypatch, case):
    task, inputs = case["operation"], case["inputs"]
    monkeypatch.setattr(templates, "load_active_prompt", templates.builtin)
    if task == templates.TASK_CHUNK_COMBINED:
        corrected = llm.remove_speech_fillers(inputs["original_text"])
        response = json.dumps(dict(type="TEMAT", topic="Temat", summary="Treść.", corrected_text=corrected))
    else:
        response = "### TEMAT: Temat\nAla omawia projekt i wraca do rozmowy."
    ask = Mock(return_value=SimpleNamespace(response_text=response, total_tokens=10))
    monkeypatch.setattr(ai, "ai_ask", ask)

    PASSES[task](model="test", **inputs)

    args, kwargs = ask.call_args
    assert args[0].encode("utf-8") == case["user"].encode("utf-8")
    assert kwargs["system_prompt"] == case["system"]
    assert kwargs["prompt_version"] == f"{task}-builtin"
    assert kwargs["operation"] == task
    assert kwargs["response_format"] == (
        llm._COMBINED_TRANSCRIPT_RESPONSE_SCHEMA if task == templates.TASK_CHUNK_COMBINED else None
    )


@pytest.mark.parametrize("kind", ["TEMAT", "REKLAMA"])
def test_retries_and_fallback_record_only_the_producers(monkeypatch, kind):
    source = "Pełny tekst transkrypcji. " * 10
    combined, rewrite, summary = templates.TASK_CHUNK_COMBINED, templates.TASK_CHUNK_REWRITE, templates.TASK_CHUNK_SUMMARY
    script = ["niepoprawny JSON", "{}", "", f"### {kind}: Temat\n{source}"]
    if kind == "TEMAT":
        script.append("Streszczenie.")
    ask = Mock(side_effect=[SimpleNamespace(response_text=response) for response in script])
    monkeypatch.setattr(ai, "ai_ask", ask)
    active = {
        combined: templates.ResolvedTemplate(1, f"{combined}-v1", "System", "Łączna {{ text }}"),
        rewrite: templates.ResolvedTemplate(2, f"{rewrite}-v2", None, "Korekta {{ text }}"),
        summary: templates.ResolvedTemplate(3, f"{summary}-v3", None, "Streszczenie {{ text }}"),
    }
    load = Mock(side_effect=lambda task, variant: active[task])
    monkeypatch.setattr(templates, "load_active_prompt", load)
    result = llm.analyze_chunk(source, llm.BIELIK_MODEL)

    assert load.call_count == 3
    requests = ask.call_args_list
    assert requests[0] == requests[1]
    assert requests[2] == requests[3]
    assert requests[0].kwargs["prompt_version"] == active[combined].label
    assert requests[2].kwargs["prompt_version"] == active[rewrite].label
    assert result["type"] == kind
    expected = dict.fromkeys(("type", "topic", "corrected_text", "rewrite_ratio"), active[rewrite].label)
    if kind == "TEMAT":
        assert requests[4].kwargs["prompt_version"] == active[summary].label
        expected["summary"] = active[summary].label
    else:
        assert len(requests) == 4
        assert result["summary"] is None
    assert result["prompt_versions"] == expected


def test_invalid_active_template_labels_the_rendered_builtin(monkeypatch):
    task = templates.TASK_CHUNK_SEMANTIC
    active = templates.ResolvedTemplate(3, f"{task}-v3", None, "{{ unknown }}")
    monkeypatch.setattr(templates, "load_active_prompt", lambda *_args: active)
    ask = Mock(return_value=SimpleNamespace(response_text="### TEMAT: Temat\nStreszczenie."))
    monkeypatch.setattr(ai, "ai_ask", ask)

    result = llm.analyze_chunk_semantic("Tekst.", "test")

    assert result["prompt_versions"] == dict.fromkeys(("type", "topic", "summary"), f"{task}-builtin")
    assert ask.call_args.kwargs["prompt_version"] == f"{task}-builtin"


@pytest.fixture
def review(monkeypatch):
    chunk = DocumentChunk(
        id=1, run_id=1, document_id=2, position=1, type="TEMAT", topic="Temat",
        original_text="Oryginalny tekst.", corrected_text="Poprawiony tekst.", summary="Streszczenie.",
        prompt_versions={"type": "rewrite-v1", "topic": "rewrite-v1", "corrected_text": "rewrite-v1",
                         "rewrite_ratio": "rewrite-v1", "summary": "summary-v2"},
    )
    run = DocumentAnalysisRun(id=1, document_id=2, mode="transcript", model="test", speakers=[])
    section = DocumentTopicSection(id=1, position=1, title="Sekcja", summary="Treść.",
                                   prompt_versions={"title": ["rewrite-v1"], "summary": ["summary-v2"]})
    session = MagicMock()
    session.get.side_effect = lambda model, _pk, **_kw: {
        DocumentChunk: chunk, DocumentAnalysisRun: run, DocumentTopicSection: section,
    }[model]
    session.scalars.return_value.all.return_value = [chunk]
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client(), chunk


def test_review_only_clears_the_label_for_the_field_changed(review):
    client, chunk = review
    assert client.patch("/chunk/1", json={"type": "TEMAT", "status": "approved"}).status_code == 200
    assert chunk.prompt_versions["type"] == "rewrite-v1"
    response = client.patch("/chunk/1", json={"topic": "Inny temat"})
    assert response.status_code == 200
    assert response.json["chunk"]["prompt_versions"] == {
        "type": "rewrite-v1", "corrected_text": "rewrite-v1", "rewrite_ratio": "rewrite-v1", "summary": "summary-v2",
    }
    response = client.patch("/topic_section/1", json={"title": "Nowy tytuł"})
    assert response.status_code == 200
    assert response.json["topic_section"]["prompt_versions"] == {"summary": ["summary-v2"]}


@pytest.mark.parametrize("mode, has_correction", [("semantic", True), ("semantic", False), ("full", True)])
def test_reanalyzing_a_single_chunk_replaces_only_the_outputs_it_produces(review, monkeypatch, mode, has_correction):
    client, chunk = review
    semantic = mode == "semantic" and has_correction
    if not has_correction:
        chunk.corrected_text = None
    expected = dict.fromkeys(("type", "topic", "summary"), "semantic-v4" if semantic else "combined-v5")
    if not semantic:
        expected.update(corrected_text="combined-v5", rewrite_ratio="combined-v5")
    analyze = Mock(return_value={
        "type": "REKLAMA", "topic": "Sponsor", "summary": None, "corrected_text": "Nowa korekta.",
        "rewrite_ratio": None if semantic else 110, "prompt_versions": expected,
    })
    monkeypatch.setattr(llm, "analyze_chunk_semantic" if semantic else "analyze_chunk", analyze)

    response = client.post("/chunk/1/reanalyze", json={"mode": mode})

    assert response.status_code == 200
    assert chunk.corrected_text == ("Poprawiony tekst." if semantic else "Nowa korekta.")
    assert chunk.prompt_versions == ({**expected, "corrected_text": "rewrite-v1"} if semantic else expected)
    assert response.json["chunk"]["prompt_versions"] == chunk.prompt_versions


def test_editing_search_terms_clears_only_their_dependency():
    doc = Document(chunk_prompt_versions={"search_terms": ["chunk_summary-v1"], "tags": {"temat": ["chunk_summary-v1"]}})
    doc.set_search_terms("ręczne frazy")
    assert doc.search_terms_prompt_version is None
    assert doc.chunk_prompt_versions == {"tags": {"temat": ["chunk_summary-v1"]}}


def test_reanalysis_does_not_replace_a_concurrent_review(review, monkeypatch):
    client, chunk = review
    session = routes.get_scoped_session()

    def refresh(row, *, with_for_update):
        assert with_for_update
        row.original_text = "Nowsza wersja tekstu."

    session.refresh.side_effect = refresh
    monkeypatch.setattr(llm, "analyze_chunk", Mock(return_value={}))

    response = client.post("/chunk/1/reanalyze")

    assert response.status_code == 409
    assert chunk.prompt_versions["corrected_text"] == "rewrite-v1"
    session.commit.assert_not_called()
    session.rollback.assert_called_once()
