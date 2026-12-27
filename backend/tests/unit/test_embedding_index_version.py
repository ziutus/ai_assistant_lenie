"""Index versions in document_embeddings: writes, deletes, search and Obsidian reimport."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from library.db.models import DocumentEmbedding
from library.document_repository import DocumentRepository
from library.models.embedding_result import EmbeddingResult
from library.obsidian_reimport_service import _has_complete_embeddings, _reimport_one_note
from library.text_functions import get_hash

# A note the two splitters cut differently: version 1 keeps a heading-only piece.
NOTE = "## Sekcja\n" + "\n\n".join(
    "To jest dość długie zdanie w notatce o rynku ropy, powtórzone wiele razy. " * 9 for _ in range(4)
) + "\n## Koniec\nkoniec"


def _config(version):
    config = MagicMock()
    config.get.return_value = version
    return patch("library.embedding_chunking.load_config", return_value=config)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    DocumentEmbedding.__table__.create(engine)
    with Session(engine) as s:
        yield s


def _add(session, text, version, document_id=1):
    session.add(DocumentEmbedding(document_id=document_id, model="m", text=text, embedding=[0.1],
                                  index_version=version))
    session.flush()


def _versions(session):
    return sorted(session.scalars(select(DocumentEmbedding.index_version)).all())


class TestRepositoryWrites:
    def test_add_uses_the_active_version_by_default(self):
        for configured, expected in ((None, 1), ("2", 2)):
            session = MagicMock()
            with _config(configured):
                DocumentRepository(session).embedding_add(1, [0.1], "pl", "t", "t", "m")
            assert session.add.call_args.args[0].index_version == expected

    def test_explicit_version_wins(self):
        session = MagicMock()
        with _config(None):
            DocumentRepository(session).embedding_add(1, [0.1], "pl", "t", "t", "m", index_version=2)
        assert session.add.call_args.args[0].index_version == 2

    def test_delete_without_a_version_removes_stale_rows_of_every_version(self, session):
        _add(session, "a", 1)
        _add(session, "a", 2)
        DocumentRepository(session).embedding_delete(1, "m")
        assert _versions(session) == []

    def test_delete_of_one_version_keeps_the_other(self, session):
        _add(session, "a", 1)
        _add(session, "a", 2)
        DocumentRepository(session).embedding_delete(1, "m", index_version=2)
        assert _versions(session) == [1]


class TestSearchReadsOneVersion:
    def _sql(self, configured, **kwargs):
        session = MagicMock()
        session.execute.return_value.all.return_value = []
        with _config(configured):
            DocumentRepository(session).get_similar([0.1], "m", **kwargs)
        statement = session.execute.call_args.args[0]
        return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": False})), \
            statement.compile(dialect=postgresql.dialect()).params

    @pytest.mark.parametrize("configured, kwargs, expected", [
        (None, {}, 1), ("2", {}, 2), (None, {"index_version": 2}, 2),
    ])
    def test_both_the_ranking_and_the_short_fragment_sibling_are_filtered(self, configured, kwargs, expected):
        sql, params = self._sql(configured, **kwargs)

        assert sql.count("index_version =") == 2
        assert {v for k, v in params.items() if k.startswith("index_version")} == {expected}


class TestObsidianReimportUnchangedNote:
    """Deploying the new splitter must not re-embed notes that did not change."""

    def _legacy_parts(self):
        from library.embedding_chunking import fragments

        legacy = [f.text for f in fragments(NOTE, version=1)]
        assert legacy != [f.text for f in fragments(NOTE, version=2)]
        return legacy

    def _reimport(self, tmp_path, session, configured):
        note = tmp_path / "note.md"
        note.write_text(NOTE, encoding="utf-8")
        doc = MagicMock(id=1, obsidian_source_hash=get_hash(NOTE), processing_status="EMBEDDING_EXIST",
                        processing_error_code=None, is_private=False, text=NOTE, text_md=NOTE, title="note",
                        language="pl", tags=None)
        repo = MagicMock()
        with _config(configured), \
             patch("library.obsidian_reimport_service.Document.get_by_url", return_value=doc), \
             patch("library.obsidian_reimport_service.request_suggestions"), \
             patch("library.embedding.get_embedding", return_value=EmbeddingResult(
                 text="t", embedding=[0.1], status="success")) as embed:
            outcome = _reimport_one_note(session, MagicMock(), repo, "m", tmp_path, note, False)
        return outcome, embed, repo

    @pytest.mark.parametrize("with_inactive_rows", [False, True])
    def test_default_config_skips_it(self, tmp_path, session, with_inactive_rows):
        for part in self._legacy_parts():
            _add(session, part, 1)
        if with_inactive_rows:  # a backfill of version 2 that is not switched on yet
            _add(session, "inny fragment z nowego podziału", 2)

        outcome, embed, repo = self._reimport(tmp_path, session, None)

        assert outcome == "skipped"
        embed.assert_not_called()
        repo.embedding_delete.assert_not_called()

    def test_completeness_looks_only_at_the_active_version(self, session):
        _add(session, "a", 1)
        _add(session, "b", 2)
        with _config(None):
            assert _has_complete_embeddings(session, 1, "m", ["a"])
        with _config("2"):
            assert _has_complete_embeddings(session, 1, "m", ["b"])
            assert not _has_complete_embeddings(session, 1, "m", ["a"])

    def test_switched_on_without_a_backfill_it_would_re_embed(self, tmp_path, session):
        for part in self._legacy_parts():
            _add(session, part, 1)

        outcome, embed, _ = self._reimport(tmp_path, session, "2")

        assert outcome == "updated"
        embed.assert_called()
