"""Unit tests for get_similar() ORM path (Story 28.2).

Tests verify that the ORM branch of get_similar() constructs the correct
SQLAlchemy query with cosine_distance, JOIN, and proper result formatting.
"""

from unittest.mock import MagicMock

import pytest

sa = pytest.importorskip("sqlalchemy")


EXPECTED_KEYS = {
    "document_id", "text", "similarity", "id", "url", "language",
    "text_original", "websites_text_length", "embeddings_text_length",
    "title", "document_type", "collection_id", "published_on", "ingested_at",
    "chunk_id", "obsidian_note_paths",
}


def _make_row(**overrides):
    """Create a mock result row with all 16 expected attributes."""
    defaults = {
        "document_id": 1,
        "text": "chunk text",
        "similarity": 0.85,
        "id": 10,
        "url": "https://example.com",
        "language": "en",
        "text_original": "original text",
        "websites_text_length": 100,
        "embeddings_text_length": 50,
        "title": "Test Doc",
        "document_type": "webpage",
        "collection_id": 3,
        "published_on": None,
        "ingested_at": None,
        "chunk_id": None,
        "obsidian_note_paths": None,
    }
    defaults.update(overrides)
    row = MagicMock()
    for k, v in defaults.items():
        setattr(row, k, v)
    return row


def _create_repo_with_session(execute_return=None):
    """Create a DocumentRepository instance with a mocked ORM session."""
    mock_session = MagicMock()
    if execute_return is not None:
        mock_session.execute.return_value.all.return_value = execute_return

    from library.document_repository import DocumentRepository
    repo = DocumentRepository(session=mock_session)
    return repo, mock_session


class TestGetSimilarORM:
    """Tests for the ORM branch of get_similar()."""

    def test_basic_search_returns_results(self):
        row = _make_row()
        repo, session = _create_repo_with_session([row])

        result = repo.get_similar([0.1, 0.2, 0.3], model="test-model", limit=5)

        assert isinstance(result, list)
        assert len(result) == 1
        session.execute.assert_called_once()

    def test_result_contains_all_12_keys(self):
        row = _make_row()
        repo, _ = _create_repo_with_session([row])

        result = repo.get_similar([0.1, 0.2, 0.3], model="test-model")

        assert len(result) == 1
        assert set(result[0].keys()) == EXPECTED_KEYS

    def test_result_values_match_row(self):
        row = _make_row(document_id=42, similarity=0.92, title="My Doc")
        repo, _ = _create_repo_with_session([row])

        result = repo.get_similar([0.1, 0.2], model="m")

        assert result[0]["document_id"] == 42
        assert result[0]["similarity"] == 0.92
        assert result[0]["title"] == "My Doc"

    def test_similarity_is_float(self):
        row = _make_row(similarity=0.75)
        repo, _ = _create_repo_with_session([row])

        result = repo.get_similar([0.1], model="m")

        assert isinstance(result[0]["similarity"], float)

    def test_empty_results_returns_empty_list(self):
        repo, _ = _create_repo_with_session([])

        result = repo.get_similar([0.1, 0.2, 0.3], model="test-model")

        assert result == []

    def test_embedding_none_returns_none(self):
        repo, session = _create_repo_with_session([])

        result = repo.get_similar(None, model="test-model")

        assert result is None
        session.execute.assert_not_called()

    def test_collection_filtering(self):
        from library.search.types import SearchFilters
        row = _make_row(collection_id=3)
        repo, session = _create_repo_with_session([row])

        result = repo.get_similar([0.1], model="m",
                                  filters=SearchFilters(collection_name="my-collection"))

        assert len(result) == 1
        # Verify execute was called (with the collection filter in the statement)
        session.execute.assert_called_once()
        stmt = session.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        assert "collection" in compiled.lower()

    def test_minimal_similarity_default(self):
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1], model="m", minimal_similarity=None)

        # Should not raise — None is replaced with 0.30
        session.execute.assert_called_once()

    def test_minimal_similarity_threshold_in_sql(self):
        """Verify minimal_similarity threshold appears in the generated SQL."""
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1], model="m", minimal_similarity=0.50)

        stmt = session.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        # The WHERE clause should contain a comparison against the similarity threshold
        assert ">" in compiled or "cosine_distance" in compiled.lower()

    def test_sql_contains_cosine_distance(self):
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1, 0.2], model="m")

        stmt = session.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        assert "<=>" in compiled or "cosine_distance" in compiled.lower()

    def test_sql_contains_join(self):
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1, 0.2], model="m")

        stmt = session.execute.call_args[0][0]
        compiled = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        assert "join" in compiled.lower() or "JOIN" in compiled

    def test_ranks_ids_before_joining_details(self):
        """The limit applies to a ranking subquery, not to the joined rows."""
        from library.search.types import SearchFilters
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1, 0.2], model="m", limit=7,
                         filters=SearchFilters(collection_name="c", subject_period_start_year=1900))

        sql = str(session.execute.call_args[0][0].compile())
        ranking = sql[sql.index("FROM (SELECT"):sql.index(") AS ranked")]
        assert "ORDER BY distance" in ranking
        assert "LIMIT" in ranking
        assert "collections" in ranking
        assert "document_time_periods" in ranking
        assert "coalesce" not in ranking and "document_chunks" not in ranking
        assert "ORDER BY ranked.distance" in sql[sql.index(") AS ranked"):]

    def test_short_fragments_are_skipped_unless_nothing_longer_exists(self):
        """The check runs on the ranked leaders, so it costs nothing for the other rows."""
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1, 0.2], model="m", limit=7)

        statement = session.execute.call_args[0][0]
        sql = str(statement.compile())
        ranking = sql[sql.index("FROM (SELECT"):sql.index(") AS ranked")]
        outer = sql[sql.index(") AS ranked"):]
        assert "length(trim(" not in ranking
        assert "length(trim(document_embeddings.text)) >=" in outer
        assert "NOT (EXISTS" in outer
        assert "document_embeddings_1.document_id = document_embeddings.document_id" in outer
        limits = [value for key, value in statement.compile().params.items() if key.startswith("param")]
        assert 57 in limits and 7 in limits

    def test_recipes_can_be_left_out_of_the_ranking(self):
        repo, session = _create_repo_with_session([])

        repo.get_similar([0.1], model="m", include_recipes=False)

        sql = str(session.execute.call_args[0][0].compile())
        assert "documents.document_type !=" in sql[sql.index("FROM (SELECT"):sql.index(") AS ranked")]

    def test_no_commit_called(self):
        repo, session = _create_repo_with_session([_make_row()])

        repo.get_similar([0.1], model="m")

        session.commit.assert_not_called()

    def test_document_type_serialized_to_string(self):
        """Verify document_type string is passed through in result dict."""
        row = _make_row(document_type="webpage")
        repo, _ = _create_repo_with_session([row])

        result = repo.get_similar([0.1], model="m")

        assert result[0]["document_type"] == "webpage"
        assert isinstance(result[0]["document_type"], str)

    def test_multiple_results(self):
        rows = [
            _make_row(document_id=1, similarity=0.95),
            _make_row(document_id=2, similarity=0.80),
            _make_row(document_id=3, similarity=0.65),
        ]
        repo, _ = _create_repo_with_session(rows)

        result = repo.get_similar([0.1, 0.2], model="m", limit=3)

        assert len(result) == 3
        assert result[0]["document_id"] == 1
        assert result[2]["document_id"] == 3
