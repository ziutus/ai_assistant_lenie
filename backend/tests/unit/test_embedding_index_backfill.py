"""Building index version 2: dry run, resume, failures, copied link rows, recorded cost."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from library import embedding_index_backfill as backfill  # noqa: E402
from library.db.models import DocumentEmbedding  # noqa: E402
from library.embedding_index_sources import Source  # noqa: E402
from library.llm_usage.context import current_usage_context  # noqa: E402
from library.models.embedding_result import EmbeddingResult  # noqa: E402

TEXT = " ".join(f"Zdanie numer {i} mówi o rynku ropy i gazu w Europie." for i in range(60))
DOCUMENTS = {
    1: SimpleNamespace(id=1, title="Przepis na żurek", language="pl", sources=[Source(TEXT)]),
    2: SimpleNamespace(id=2, title="Notatka", language="pl", sources=[Source(TEXT, "Temat", 7)]),
    3: SimpleNamespace(id=3, title="Link", language="pl", sources=None),
}


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    DocumentEmbedding.__table__.create(engine)
    with Session(engine) as s:
        for document_id in DOCUMENTS:
            s.add(DocumentEmbedding(document_id=document_id, model="m", language="pl", text=f"old {document_id}",
                                    embedding=[0.5], index_version=1))
        s.commit()
        s.get = lambda _entity, document_id: DOCUMENTS[document_id]
        yield s


@pytest.fixture
def calls():
    made = []

    def embed(_model, texts):
        made.append((current_usage_context()[0], list(texts)))
        return [EmbeddingResult(text=t, embedding=[0.1], status="success") for t in texts]

    with patch.object(backfill.embedding, "get_embeddings", side_effect=embed), \
            patch.object(backfill, "document_sources", lambda _s, doc, _m: doc.sources):
        yield made


def _rows(session, version):
    return session.execute(select(DocumentEmbedding).where(DocumentEmbedding.index_version == version)
                           .order_by(DocumentEmbedding.document_id, DocumentEmbedding.id)).scalars().all()


def test_dry_run_writes_nothing_and_asks_for_nothing(session, calls):
    report = backfill.run(session, "m", apply=False)

    assert report["pending"] == 3 and report["built"] == 0
    assert report["fragments_to_embed"] > 0 and report["rows_to_write"] == report["fragments_to_embed"] + 1
    assert calls == [] and _rows(session, 2) == []


def test_builds_version_2_and_leaves_version_1(session, calls):
    report = backfill.run(session, "m", apply=True)

    rows = _rows(session, 2)
    assert report["built"] == 3 and report["failed"] == []
    assert {r.document_id for r in rows} == {1, 2, 3}
    assert {r.chunk_id for r in rows if r.document_id == 2} == {7}
    assert not rows[0].text.startswith("Przepis na żurek")  # the title is only in the embedded text
    assert calls[0][1][0].startswith("Przepis na żurek")
    assert [r.text for r in _rows(session, 1)] == ["old 1", "old 2", "old 3"]


def test_link_rows_are_copied_without_a_request(session, calls):
    backfill.run(session, "m", apply=True, document_ids=[3])

    assert calls == []
    assert [(r.text, list(r.embedding.to_list() if hasattr(r.embedding, "to_list") else r.embedding))
            for r in _rows(session, 2)] == [("old 3", [0.5])]


def test_requests_are_attributed_to_their_document(session, calls):
    backfill.run(session, "m", apply=True)

    assert {document_id for document_id, _ in calls} == {1, 2}


def test_an_interrupted_run_resumes_without_paying_twice(session, calls):
    first = backfill.run(session, "m", apply=True, limit=1)
    assert (first["built"], first["pending"]) == (1, 2)
    calls.clear()

    second = backfill.run(session, "m", apply=True)

    assert (second["complete"], second["built"]) == (1, 2)
    assert {document_id for document_id, _ in calls} == {2}
    calls.clear()
    assert backfill.run(session, "m", apply=True)["complete"] == 3
    assert calls == []


def test_a_failed_request_leaves_the_document_unbuilt(session, calls):
    with patch.object(backfill.embedding, "get_embeddings",
                      return_value=[EmbeddingResult(text="t", status="error", error_message="HTTP 500")]):
        report = backfill.run(session, "m", apply=True, document_ids=[1])

    assert report["failed"] == [1] and _rows(session, 2) == []


def test_a_changed_document_is_rebuilt_not_duplicated(session, calls):
    backfill.run(session, "m", apply=True, document_ids=[1])
    expected = len(_rows(session, 2))
    session.add(DocumentEmbedding(document_id=1, model="m", text="stale", embedding=[0.1], index_version=2))
    session.commit()

    assert backfill.run(session, "m", apply=True, document_ids=[1])["built"] == 1
    assert len(_rows(session, 2)) == expected


def test_refuses_to_run_after_the_switch(capsys):
    with patch.object(backfill, "active_index_version", return_value=2), \
            patch.object(backfill, "get_session") as get_session:
        assert backfill.main(["--apply"]) == 2
    get_session.assert_not_called()


def test_paid_paragraphization_is_not_reachable():
    source = open(backfill.__file__, encoding="utf-8").read()
    assert "document_analysis_service" not in source and "ai_ask" not in source
