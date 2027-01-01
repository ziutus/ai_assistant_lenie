from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from library import link_embeddings


def _session(stored, documents):
    session = MagicMock()
    session.execute.side_effect = [stored, documents]
    return session


def test_link_text_joins_title_and_summary():
    assert link_embeddings.link_text(" Tytuł ", "Opis") == "Tytuł Opis"
    assert link_embeddings.link_text(None, " ") == ""


def test_pending_links_are_missing_or_stale(monkeypatch):
    monkeypatch.setattr(link_embeddings, "active_index_version", lambda: 2)
    session = _session(
        stored=[(1, "Aktualny Opis"), (2, "Stary tytuł")],
        documents=[(4, None, None, "pl"), (3, "Nowy", None, None), (2, "Nowy tytuł", None, "en"),
                   (1, "Aktualny", "Opis", "pl")],
    )

    assert link_embeddings.pending_links(session, "m") == [(3, "Nowy", "pl"), (2, "Nowy tytuł", "en")]


def test_embed_links_replaces_the_vector_and_commits(monkeypatch):
    monkeypatch.setattr(link_embeddings, "active_index_version", lambda: 2)
    monkeypatch.setattr(link_embeddings, "pending_links", lambda *a: [(3, "Nowy", "pl"), (5, "Inny", "pl")])
    monkeypatch.setattr(link_embeddings.embedding, "get_embeddings", lambda model, texts: [
        SimpleNamespace(status="success", embedding=[0.1]),
        SimpleNamespace(status="error", embedding=None, error_message="x"),
    ])
    repo = MagicMock()
    monkeypatch.setattr(link_embeddings, "DocumentRepository", lambda session: repo)
    document = SimpleNamespace(processing_status="READY_FOR_EMBEDDING")
    session = MagicMock()
    session.get.return_value = document

    assert link_embeddings.embed_links(session, "m") == {"pending": 2, "embedded": 1, "failed": 1}
    repo.embedding_delete.assert_called_once_with(3, "m", index_version=2)
    repo.embedding_add.assert_called_once_with(3, [0.1], "pl", "Nowy", "Nowy", "m", index_version=2)
    assert document.processing_status == "EMBEDDING_EXIST"
    session.commit.assert_called_once()


def test_embed_links_raises_when_the_provider_fails(monkeypatch):
    monkeypatch.setattr(link_embeddings, "active_index_version", lambda: 2)
    monkeypatch.setattr(link_embeddings, "pending_links", lambda *a: [(3, "Nowy", "pl")])
    monkeypatch.setattr(link_embeddings.embedding, "get_embeddings", lambda model, texts: [
        SimpleNamespace(status="error", embedding=None, error_message="boom")])

    with pytest.raises(RuntimeError, match="boom"):
        link_embeddings.embed_links(MagicMock(), "m")
