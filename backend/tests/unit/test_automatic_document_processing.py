from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import Flask, g

from library import automatic_document_processing as automatic
from library import chunk_review_routes as routes
from library import chunk_llm_analysis as llm
from library import document_analysis_service as analysis
from library.db.models import Document, DocumentAnalysisRun, DocumentChunk


@pytest.fixture
def api(monkeypatch):
    session = MagicMock()
    session.scalar.return_value = None
    session.scalars.return_value.first.return_value = None
    session.get.return_value = Document(id=42, document_type="webpage", text_md="Treść artykułu. " * 20)
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    wake_worker = MagicMock()
    monkeypatch.setattr(routes, "start_analysis_worker", wake_worker)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)

    @app.before_request
    def authenticate():
        g.auth = SimpleNamespace(kind="service")

    return app.test_client(), session, wake_worker


URL = "/document/42/process_automatically"


def test_preview_is_read_only_and_start_uses_the_same_persistent_queue(api):
    client, session, wake_worker = api
    response = client.post(URL, json={"dry_run": True, "chunk_size": 3000})
    assert response.status_code == 200
    assert response.json["allowed"]
    assert response.json["plan"] == {
        "mode": "article", "model": routes.DEFAULT_LLM_MODEL, "chunk_size": 3000,
        "steps": ["analyze_chunks", "review_chunks", "generate_embeddings"], "max_noise_percent": 30,
    }
    session.add.assert_not_called()
    session.commit.assert_not_called()
    wake_worker.assert_not_called()

    response = client.post(URL, json={"chunk_size": 3000})
    assert response.status_code == 202
    job = session.add.call_args.args[0]
    assert job.id == response.json["job_id"]
    assert job.parameters["automatic"]
    assert job.parameters["chunk_size"] == 3000
    session.commit.assert_called_once()
    wake_worker.assert_called_once()


@pytest.mark.parametrize(("document_type", "reason"), [("youtube", "Brak transkrypcji"), ("email", "obsługuje")])
def test_preview_and_start_explain_unsupported_sources(api, document_type, reason):
    client, session, _ = api
    session.get.return_value = Document(id=42, document_type=document_type)
    response = client.post(URL, json={"dry_run": True})
    assert not response.json["allowed"]
    assert reason in response.json["reasons"][0]
    assert client.post(URL, json={}).status_code == 409
    session.add.assert_not_called()


@pytest.mark.parametrize(("index", "reason"), [(0, "embeddingi"), (1, "aktywne zadanie"), (3, "ręcznym")])
def test_blocks_existing_embeddings_active_jobs_and_manual_chunk_edits(api, index, reason):
    client, session, _ = api
    values = [None] * 6
    values[index] = 123
    session.scalar.side_effect = values
    response = client.post(URL, json={"dry_run": True})
    assert not response.json["allowed"]
    assert reason in response.json["reasons"][0]
    session.add.assert_not_called()


def test_blocks_a_manual_embedding_job(api, monkeypatch):
    client, session, _ = api
    monkeypatch.setattr(routes, "_embedding_jobs", {"manual": {"document_id": 42, "status": "running"}})
    response = client.post(URL, json={"dry_run": True})
    assert not response.json["allowed"]
    assert response.json["reasons"] == ["Dokument ma aktywne zadanie."]
    session.add.assert_not_called()


def chunk(position, kind, size, status="pending"):
    return DocumentChunk(position=position, type=kind, original_text="a" * size, status=status)


@pytest.mark.parametrize(("chunks", "reasons"), [
    ([chunk(1, "TEMAT", 70), chunk(2, "REKLAMA", 10), chunk(3, "SZUM", 20)], []),
    ([chunk(1, "TEMAT", 69), chunk(2, "REKLAMA", 10), chunk(3, "SZUM", 21)], ["przekraczają 30%"]),
    ([chunk(1, "TEMAT", 60), chunk(2, "TEMAT", 40, "needs_reanalysis")], ["fragmentów: 2"]),
    ([chunk(1, "ZRODLA", 100)], ["Brak fragmentów typu TEMAT"]),
])
def test_review_boundary_counts_original_characters(chunks, reasons):
    report = automatic.review_report(chunks)
    assert report["status"] == ("needs_review" if reasons else "reviewed")
    assert all(reason in " ".join(report["reasons"]) for reason in reasons)


def test_approval_report_and_embedding_checkpoint_can_resume(monkeypatch):
    doc = Document(id=42)
    job = SimpleNamespace(document_id=42, parameters={"source_digest": automatic.source_digest(doc)})
    run = SimpleNamespace(id=12, status="created", chunks=[
        chunk(1, "TEMAT", 75), chunk(2, "REKLAMA", 20), chunk(3, "ZRODLA", 5),
    ])
    session = MagicMock()
    session.get.side_effect = lambda model, *args, **kwargs: doc if model is Document else job
    session.scalars.return_value.all.return_value = run.chunks
    embeddings = MagicMock(side_effect=RuntimeError("indexing interrupted"))
    monkeypatch.setattr(analysis, "generate_embeddings_from_run", embeddings)
    with pytest.raises(RuntimeError, match="interrupted"):
        automatic.complete_automatic_run(session, run, "job", MagicMock())

    assert run.status == "reviewed"
    assert [row.status for row in run.chunks] == ["approved", "skipped", "skipped"]
    assert job.parameters["result"]["skipped_by_type"] == {"REKLAMA": 1, "ZRODLA": 1}
    session.commit.assert_called_once()

    embeddings.side_effect = lambda *args, checkpoint, **kwargs: checkpoint({"embeddings_created": 2})
    automatic.complete_automatic_run(session, run, "job", MagicMock())
    automatic.complete_automatic_run(session, run, "job", MagicMock())
    assert embeddings.call_count == 2
    assert job.parameters["result"]["embeddings"]["embeddings_created"] == 2


def test_failed_chunk_leaves_everything_for_manual_review(monkeypatch):
    doc = Document(id=42)
    job = SimpleNamespace(document_id=42, parameters={"source_digest": automatic.source_digest(doc)})
    run = SimpleNamespace(id=12, status="created", chunks=[
        chunk(1, "TEMAT", 75), chunk(2, "TEMAT", 25, "needs_reanalysis"),
    ])
    session = MagicMock()
    session.get.side_effect = lambda model, *args, **kwargs: doc if model is Document else job
    session.scalars.return_value.all.return_value = run.chunks
    embeddings = MagicMock()
    monkeypatch.setattr(analysis, "generate_embeddings_from_run", embeddings)
    automatic.complete_automatic_run(session, run, "job", MagicMock())
    assert run.status == "in_review"
    assert [row.status for row in run.chunks] == ["pending", "needs_reanalysis"]
    assert job.parameters["result"]["approved"] == 0
    embeddings.assert_not_called()


def test_transcript_uses_semantic_prompt_without_rewriting_and_persists_failed_chunk(monkeypatch):
    source = "## Wprowadzenie\n\n" + "Treść wypowiedzi. " * 22 + "\n\n## Rozmowa\n\n" + ">> Druga wypowiedź. " * 22
    doc = Document(id=42, document_type="youtube", text=source)
    session = MagicMock()
    session.scalar.return_value = None
    session.scalars.return_value.first.return_value = None
    session.scalars.return_value.all.return_value = []
    job = SimpleNamespace(parameters={"automatic": True}, run_id=None)
    session.get.return_value = job
    monkeypatch.setattr(Document, "get_by_id", staticmethod(lambda *_: doc))
    monkeypatch.setattr("library.cited_publications.refresh_document_cited_publications", lambda *_: {"publications": []})
    session.add.side_effect = lambda row: setattr(row, "id", 12) if isinstance(row, DocumentAnalysisRun) else None
    rewrite = MagicMock()
    speakers = MagicMock()
    semantic = MagicMock(side_effect=lambda text, *_args, **_kwargs: {
        "type": "TEMAT", "topic": "Wprowadzenie", "summary": "Omówienie tematu",
        "corrected_text": text, "rewrite_ratio": None, "prompt_versions": {"summary": "semantic-v2"},
    } if "Wprowadzenie" in text else llm.parse_rewritten_chunk("brak nagłówka", strict=True))
    monkeypatch.setattr(llm, "analyze_chunk", rewrite)
    monkeypatch.setattr(llm, "extract_speaker_info", speakers)
    monkeypatch.setattr(llm, "analyze_chunk_semantic", semantic)

    run = analysis.DocumentAnalysisService(session).create_run(
        42, "model-testowy", mode="transcript", automatic_job_id="job",
    )
    chunks = [call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], DocumentChunk)]
    assert job.run_id == run.id == 12
    assert doc.text == source
    assert [chunk.status for chunk in chunks] == ["pending", "needs_reanalysis"]
    assert all(chunk.corrected_text is None for chunk in chunks)
    assert chunks[0].prompt_versions["summary"] == "semantic-v2"
    rewrite.assert_not_called()
    speakers.assert_not_called()
