"""Unit tests for Flask endpoints migrated to ORM (Story 27.3).

Tests verify that Flask route handlers correctly use ORM models and scoped sessions
while preserving the exact API response formats expected by the frontend.
"""

from unittest.mock import ANY, MagicMock, patch

import pytest

sa = pytest.importorskip("sqlalchemy")

# Headers sent with every request (auth is mocked in fixture, but headers don't hurt)
API_HEADERS = {"x-api-key": "test-api-key"}


@pytest.fixture()
def client():
    """Create Flask test client with auth bypassed.

    Auth is bypassed by mocking check_auth_header — the real config may
    load secrets from Vault/AWS SSM, making env patching insufficient.
    """
    import server
    server.app.config["TESTING"] = True
    with patch.object(server, "check_auth_header"):
        with server.app.test_client() as c:
            yield c


# ---------------------------------------------------------------------------
# /website_list
# ---------------------------------------------------------------------------


class TestWebsiteList:
    def test_returns_correct_format(self, client):
        mock_list = [{"id": 1, "url": "https://example.com", "title": "Test",
                       "document_type": "webpage", "ingested_at": "2026-03-09 10:30:45",
                       "processing_status": "URL_ADDED", "processing_error_code": "NONE",
                       "note": None, "collection_id": None, "uuid": None}]
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = MagicMock()
                repo_instance.get_list.side_effect = lambda **kw: 1 if kw.get("count") else mock_list
                MockRepo.return_value = repo_instance

                resp = client.get("/website_list?type=webpage", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["message"] == "Dane odczytane pomyślnie."
        assert data["encoding"] == "utf8"
        assert "websites" in data
        assert data["all_results_count"] == 1

    def test_passes_query_params(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = MagicMock()
                repo_instance.get_list.side_effect = lambda **kw: 0 if kw.get("count") else []
                MockRepo.return_value = repo_instance

                client.get(
                    "/website_list?type=link&processing_status=URL_ADDED&search_in_document=test"
                    "&page=3&limit=25&without_embedding=true",
                    headers=API_HEADERS,
                )

                calls = repo_instance.get_list.call_args_list
                assert len(calls) == 2
                assert calls[0].kwargs["document_type"] == "link"
                assert calls[0].kwargs["processing_status"] == "URL_ADDED"
                assert calls[0].kwargs["search_in_documents"] == "test"
                assert calls[0].kwargs["limit"] == 25
                assert calls[0].kwargs["offset"] == 2
                assert calls[0].kwargs["without_embedding"] is True
                assert calls[1].kwargs["without_embedding"] is True
                assert "limit" not in calls[1].kwargs
                assert "offset" not in calls[1].kwargs

    @pytest.mark.parametrize("query", ["page=bad", "limit=bad"])
    def test_rejects_invalid_pagination(self, client, query):
        resp = client.get(f"/website_list?{query}", headers=API_HEADERS)
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# /website_list_neighbors
# ---------------------------------------------------------------------------


class TestWebsiteListNeighbors:
    def _mock_repo(self, MockRepo, all_ids):
        """Wire a fake DocumentRepository whose get_list() paginates all_ids
        exactly like the real ORM-backed one (count=True / limit+offset)."""
        repo_instance = MagicMock()

        def get_list(**kw):
            if kw.get("count"):
                return len(all_ids)
            limit, offset = kw["limit"], kw["offset"]
            page = all_ids[offset * limit: offset * limit + limit]
            return [{"id": doc_id} for doc_id in page]

        repo_instance.get_list.side_effect = get_list
        MockRepo.return_value = repo_instance
        return repo_instance

    def test_finds_previous_and_next_across_pages(self, client):
        # 250 ids spanning three 100-row pages; target sits in the middle page.
        all_ids = list(range(1000, 750, -1))
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                self._mock_repo(MockRepo, all_ids)
                resp = client.get(
                    "/website_list_neighbors?document_id=900", headers=API_HEADERS,
                )

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["previous_id"] == 901
        assert data["next_id"] == 899

    def test_first_result_has_no_previous(self, client):
        all_ids = [10430, 10429, 10428]
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                self._mock_repo(MockRepo, all_ids)
                resp = client.get(
                    "/website_list_neighbors?q=S%C4%85siad&document_id=10430",
                    headers=API_HEADERS,
                )

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["previous_id"] is None
        assert data["next_id"] == 10429

    def test_q_param_maps_to_search_in_documents(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = self._mock_repo(MockRepo, [10430])
                client.get(
                    "/website_list_neighbors?q=S%C4%85siad&document_id=10430",
                    headers=API_HEADERS,
                )

        calls = repo_instance.get_list.call_args_list
        assert calls[0].kwargs["search_in_documents"] == "Sąsiad"

    def test_document_not_in_filtered_result_returns_nulls(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                self._mock_repo(MockRepo, [1, 2, 3])
                resp = client.get(
                    "/website_list_neighbors?document_id=999", headers=API_HEADERS,
                )

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["previous_id"] is None
        assert data["next_id"] is None

    def test_requires_document_id(self, client):
        resp = client.get("/website_list_neighbors", headers=API_HEADERS)
        assert resp.status_code == 400

    @pytest.mark.parametrize("query", ["document_id=1&sort=bogus", "document_id=1&topic_match=bogus"])
    def test_rejects_invalid_filters(self, client, query):
        resp = client.get(f"/website_list_neighbors?{query}", headers=API_HEADERS)
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# /website_count
# ---------------------------------------------------------------------------


class TestWebsiteCount:
    def test_returns_correct_format(self, client):
        mock_counts = {"webpage": 10, "link": 5, "ALL": 15}
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = MagicMock()
                repo_instance.get_count_by_type.return_value = mock_counts
                MockRepo.return_value = repo_instance

                resp = client.get("/website_count", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["counts"] == mock_counts


# ---------------------------------------------------------------------------
# /website_get
# ---------------------------------------------------------------------------


class TestWebsiteGet:
    def test_found_with_reach(self, client):
        mock_doc = MagicMock()
        mock_doc.dict.return_value = {
            "id": 42, "url": "https://example.com", "title": "Test Doc",
            "next_id": 43, "next_type": "link", "previous_id": 41, "previous_type": "webpage",
            "summary": None, "language": "en", "tags": None, "text": "content",
            "paywall": False, "ingested_at": "2026-03-09 10:00:00",
            "document_type": "webpage", "source": None, "published_on": None,
            "original_id": None, "document_length": None, "chapter_list": None,
            "outline_md": "### Topic\n\nDescription.",
            "processing_status": "URL_ADDED", "processing_error_code": "NONE",
            "text_raw": None, "transcript_job_id": None, "ai_summary_needed": False,
            "byline": None, "note": None, "uuid": None, "collection_id": None,
            "text_md": None, "transcript_needed": False,
        }
        mock_session = MagicMock()
        mock_session.execute.return_value.scalar.return_value = 0  # embeddings/chunks counts
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.get("/website_get?id=42", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["id"] == 42
        assert data["outline_md"] == "### Topic\n\nDescription."
        assert data["next_id"] == 43
        assert data["embeddings_count"] == 0
        assert data["approved_chunks_count"] == 0
        assert data["analysis_chunks_count"] == 0
        assert data["pending_chunks_count"] == 0
        mock_service.get_document.assert_called_once_with(42)

    def test_not_found_returns_404(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = None
                MockDS.return_value = mock_service

                resp = client.get("/website_get?id=999", headers=API_HEADERS)

        assert resp.status_code == 404
        data = resp.get_json()
        assert data["status"] == "error"
        assert data["message"] == "Document not found"

    def test_missing_id_returns_400(self, client):
        resp = client.get("/website_get", headers=API_HEADERS)
        assert resp.status_code == 400

    def _mock_doc(self, *, text="Pełna treść artykułu.", text_raw=None):
        mock_doc = MagicMock()
        mock_doc.text = text
        mock_doc.text_raw = text_raw
        mock_doc.dict.return_value = {
            "id": 42, "url": "https://example.com", "title": "Test Doc",
            "next_id": None, "next_type": None, "previous_id": None, "previous_type": None,
            "summary": None, "language": "en", "tags": None, "text": text,
            "paywall": False, "ingested_at": "2026-03-09 10:00:00",
            "document_type": "webpage", "source": None, "published_on": None,
            "original_id": None, "document_length": None, "chapter_list": None,
            "processing_status": "URL_ADDED", "processing_error_code": "NONE",
            "text_raw": text_raw, "transcript_job_id": None, "ai_summary_needed": False,
            "byline": None, "note": None, "uuid": None, "collection_id": None,
            "text_md": None, "transcript_needed": False,
        }
        return mock_doc

    def test_include_text_default_keeps_text_fields(self, client):
        mock_doc = self._mock_doc(text="Pełna treść artykułu.")
        mock_session = MagicMock()
        mock_session.execute.return_value.scalar.return_value = 0
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.get("/website_get?id=42", headers=API_HEADERS)

        data = resp.get_json()
        assert data["text"] == "Pełna treść artykułu."
        assert "text_raw" in data
        assert "text_md" in data
        assert data["text_length"] == len("Pełna treść artykułu.")

    def test_include_text_0_omits_text_fields_but_keeps_length(self, client):
        mock_doc = self._mock_doc(text="Pełna treść artykułu.")
        mock_session = MagicMock()
        mock_session.execute.return_value.scalar.return_value = 0
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.get("/website_get?id=42&include_text=0", headers=API_HEADERS)

        data = resp.get_json()
        assert "text" not in data
        assert "text_raw" not in data
        assert "text_md" not in data
        assert data["text_length"] == len("Pełna treść artykułu.")
        assert data["id"] == 42  # other metadata still present

    def test_text_length_falls_back_to_text_raw(self, client):
        # Raw states (URL_ADDED/DOCUMENT_INTO_DATABASE) only have text_raw —
        # /lenie-obsidian-note Step 1a relies on text_length being non-zero here too.
        mock_doc = self._mock_doc(text=None, text_raw="Surowy html-markdown.")
        mock_session = MagicMock()
        mock_session.execute.return_value.scalar.return_value = 0
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.get("/website_get?id=42&include_text=0", headers=API_HEADERS)

        data = resp.get_json()
        assert data["text_length"] == len("Surowy html-markdown.")


# ---------------------------------------------------------------------------
# /website_get_next_to_correct
# ---------------------------------------------------------------------------


class TestWebsiteGetNextToCorrect:
    def test_found(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = MagicMock()
                repo_instance.get_next_to_correct.return_value = (43, "link")
                MockRepo.return_value = repo_instance

                resp = client.get("/website_get_next_to_correct?id=42", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["next_id"] == 43
        assert data["next_type"] == "link"

    def test_not_found_returns_minus_one(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentRepository") as MockRepo:
                repo_instance = MagicMock()
                repo_instance.get_next_to_correct.return_value = -1
                MockRepo.return_value = repo_instance

                resp = client.get("/website_get_next_to_correct?id=9999", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["next_id"] == -1
        assert data["next_type"] == ""


# ---------------------------------------------------------------------------
# /website_delete
# ---------------------------------------------------------------------------


class TestWebsiteDelete:
    def test_delete_existing(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.delete_document.return_value = True
                MockDS.return_value = mock_service

                resp = client.delete("/website_delete?id=42", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["message"] == "Page has been deleted from database"
        mock_service.delete_document.assert_called_once_with(42)

    def test_delete_nonexistent(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.delete_document.return_value = False
                MockDS.return_value = mock_service

                resp = client.delete("/website_delete?id=999", headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["message"] == "Page doesn't exist in database"
        mock_session.rollback.assert_called_once()

    def test_delete_error_rollback(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.delete_document.side_effect = Exception("DB constraint error")
                MockDS.return_value = mock_service

                resp = client.delete("/website_delete?id=42", headers=API_HEADERS)

        assert resp.status_code == 500
        mock_session.rollback.assert_called_once()
        data = resp.get_json()
        assert data["status"] == "error"

    def test_delete_missing_id_returns_400(self, client):
        resp = client.delete("/website_delete", headers=API_HEADERS)
        assert resp.status_code == 400


@pytest.fixture()
def authenticated_security_client():
    """Exercise the real middleware, mocking only key lookup and persistence."""
    import server
    from library.auth import AuthContext

    session = MagicMock()
    def resolve(_factory, key):
        if key in {"user", "service", "read_only"}:
            return AuthContext(key, 1, "test", 1 if key == "user" else None)
        return None

    with patch.object(server, "get_scoped_session", return_value=session), \
            patch.object(server, "resolve_api_key", side_effect=resolve):
        with server.app.test_client() as test_client:
            yield test_client, session


@pytest.mark.parametrize("kind,status", [("read_only", 403), ("user", 200), ("service", 200), (None, 401)])
@pytest.mark.parametrize("use_json", [False, True])
def test_delete_auth_matrix(authenticated_security_client, kind, status, use_json):
    client, session = authenticated_security_client
    headers = {"x-api-key": kind} if kind else {}
    args = {"json": {"id": 42}} if use_json else {"query_string": {"id": 42}}
    with patch("server.DocumentService") as service:
        service.return_value.delete_document.return_value = True
        response = client.delete("/website_delete", headers=headers, **args)
        assert response.status_code == status
        if status == 200:
            service.return_value.delete_document.assert_called_once_with(42)
        else:
            service.assert_not_called()
    session.rollback.assert_not_called()


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_delete_safe_methods_are_405(authenticated_security_client, method):
    client, _ = authenticated_security_client
    with patch("server.DocumentService") as service:
        assert client.open("/website_delete?id=42", method=method,
                           headers={"x-api-key": "read_only"}).status_code == 405
        service.assert_not_called()


@pytest.mark.parametrize("value", [None, True, 1.5, [], {}, "bad", "-1", "0", "9" * 5000])
def test_delete_bad_ids_never_start_mutation(authenticated_security_client, value):
    client, session = authenticated_security_client
    with patch("server.DocumentService") as service:
        response = client.delete("/website_delete", json={"id": value}, headers={"x-api-key": "user"})
        assert response.status_code == 400
        service.assert_not_called()
        session.commit.assert_not_called()


def test_upload_preflight_does_not_list(authenticated_security_client):
    client, _ = authenticated_security_client
    with patch("server.list_uploaded_files") as lister, patch("server.storage_from_config") as storage:
        response = client.options("/uploads?limit=bad")
        assert response.status_code == 204
        assert response.data == b""
        lister.assert_not_called()
        storage.assert_not_called()
        assert client.get("/uploads").status_code == 401
        lister.assert_not_called()
        lister.return_value = []
        response = client.get("/uploads", headers={"x-api-key": "user"})
        assert response.status_code == 200
        assert response.json == {"uploads": [], "limit": 100}
        lister.assert_called_once_with(storage.return_value, 100)


def test_feed_patch_rejects_internal_url(authenticated_security_client):
    from library.db.models import FeedSource
    client, session = authenticated_security_client
    feed = FeedSource(name="test", type="rss", url="https://example.com/feed")
    session.get.return_value = feed
    with patch("library.feed_routes.get_scoped_session", return_value=session):
        response = client.patch("/feed_sources/1", json={"url": "http://127.0.0.1:8200"},
                                headers={"x-api-key": "user"})
    assert response.status_code == 400
    assert feed.url == "https://example.com/feed"
    session.commit.assert_not_called()
    session.rollback.assert_called_once()


def _feed_row(name, **extra):
    """A FeedSource with the column defaults the database would normally fill in."""
    from library.db.models import FeedSource
    values = {
        "type": "rss", "url": "https://example.com/feed", "language": "pl", "tags": [],
        "default_topic_group_ids": [], "field_mapping": {}, "skip_url_patterns": [], "skip_title_patterns": [],
        "default_state": "URL_ADDED", "auto_import": False, "auto_detect_countries": False, "disabled": False,
        "auto_analysis": [],
    }
    values.update(extra)
    return FeedSource(name=name, **values)


def test_feed_patch_renames_feed(authenticated_security_client):
    client, session = authenticated_security_client
    feed = _feed_row("Google Cloud - wszystkie uslugi")
    session.get.return_value = feed
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = client.patch("/feed_sources/1", json={"name": "  Google Cloud - release notes  "},
                                headers={"x-api-key": "user"})
    assert response.status_code == 200
    assert response.json["name"] == "Google Cloud - release notes"
    assert feed.name == "Google Cloud - release notes"
    session.commit.assert_called_once()


def test_feed_patch_without_name_keeps_name(authenticated_security_client):
    client, session = authenticated_security_client
    feed = _feed_row("News")
    session.get.return_value = feed
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = client.patch("/feed_sources/1", json={"language": "en"}, headers={"x-api-key": "user"})
    assert response.status_code == 200
    assert feed.name == "News"


@pytest.mark.parametrize("name", ["", " \t ", 123, None, "x" * 256])
def test_feed_patch_rejects_invalid_name(authenticated_security_client, name):
    client, session = authenticated_security_client
    feed = _feed_row("News")
    session.get.return_value = feed
    with patch("library.feed_routes.get_scoped_session", return_value=session):
        response = client.patch("/feed_sources/1", json={"name": name}, headers={"x-api-key": "user"})
    assert response.status_code == 400
    assert feed.name == "News"
    session.commit.assert_not_called()


def test_feed_patch_duplicate_name_returns_conflict(authenticated_security_client):
    client, session = authenticated_security_client
    session.get.return_value = _feed_row("News")
    session.commit.side_effect = sa.exc.IntegrityError("UPDATE", {}, Exception("duplicate name"))
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = client.patch("/feed_sources/1", json={"name": "Other"}, headers={"x-api-key": "user"})
    assert response.status_code == 409
    assert response.json["message"] == "feed with this name already exists"
    session.rollback.assert_called_once()


@pytest.mark.parametrize("kind", ["user", "service"])
def test_feed_create_accepts_user_and_service(authenticated_security_client, kind):
    client, session = authenticated_security_client
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = client.post(
            "/feed_sources", json={"name": "  News  ", "type": "rss", "url": "https://example.com/feed"},
            headers={"x-api-key": kind},
        )
    assert response.status_code == 201
    assert response.json["name"] == "News"
    assert response.json["type"] == "rss"
    assert response.json["url"] == "https://example.com/feed"
    assert session.add.call_args.args[0].name == "News"
    session.commit.assert_called_once()


@pytest.mark.parametrize("name", [None, "", " \t ", 123, [], "x" * 256])
def test_feed_create_rejects_invalid_name(authenticated_security_client, name):
    client, session = authenticated_security_client
    payload = {"type": "rss", "url": "https://example.com/feed"}
    if name is not None:
        payload["name"] = name
    with patch("library.feed_routes.get_scoped_session", return_value=session):
        response = client.post("/feed_sources", json=payload, headers={"x-api-key": "user"})
    assert response.status_code == 400
    session.add.assert_not_called()
    session.commit.assert_not_called()


def test_feed_create_duplicate_name_returns_conflict(authenticated_security_client):
    client, session = authenticated_security_client
    session.commit.side_effect = sa.exc.IntegrityError("INSERT", {}, Exception("duplicate name"))
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = client.post(
            "/feed_sources", json={"name": "News", "type": "rss", "url": "https://example.com/feed"},
            headers={"x-api-key": "user"},
        )
    assert response.status_code == 409
    assert response.json["message"] == "feed with this name already exists"
    session.rollback.assert_called_once()


def test_email_footer_head_is_read_only(authenticated_security_client):
    from types import SimpleNamespace
    client, session = authenticated_security_client
    session.get.return_value = SimpleNamespace(document_type="email", email_sender="a@example.com")
    session.scalar.return_value = None
    response = client.head("/document/42/email_footer_rule", headers={"x-api-key": "read_only"})
    assert response.status_code == 200
    assert response.data == b""
    session.commit.assert_not_called()
    session.add.assert_not_called()
    session.delete.assert_not_called()


# ---------------------------------------------------------------------------
# /website_similar — removed in stage 12 (POST /search is the only search
# endpoint); pin the removal so a stray revert is caught.
# ---------------------------------------------------------------------------


class TestWebsiteSimilarRemoved:
    def test_endpoint_is_gone(self, client):
        resp = client.post("/website_similar", json={"search": "x"}, headers=API_HEADERS)
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# /ai_get_embedding
# ---------------------------------------------------------------------------


class TestAiGetEmbedding:
    def test_search_service_used(self, client):
        """Verify /ai_get_embedding delegates to SearchService."""
        mock_embedding = {"text": "test text", "embedding": [0.1, 0.2], "status": "success"}
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.SearchService") as MockService:
                service_instance = MagicMock()
                service_instance.get_embedding.return_value = mock_embedding
                MockService.return_value = service_instance

                resp = client.post("/ai_get_embedding", json={
                    "search": "test text",
                }, headers=API_HEADERS, content_type="application/json")

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["text"] == "test text"
        MockService.assert_called_once_with(mock_session)
        service_instance.get_embedding.assert_called_once_with("test text")

    def test_error_returns_500(self, client):
        """Verify /ai_get_embedding returns 500 when embedding generation fails."""
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.SearchService") as MockService:
                service_instance = MagicMock()
                service_instance.get_embedding.side_effect = RuntimeError("API connection failed")
                MockService.return_value = service_instance

                resp = client.post("/ai_get_embedding", json={
                    "search": "test text",
                }, headers=API_HEADERS, content_type="application/json")

        assert resp.status_code == 500
        data = resp.get_json()
        assert data["status"] == "error"
        # Generic message — internal error details are logged, not leaked to the client
        assert data["message"] == "Error generating embedding"
        assert "API connection failed" not in data["message"]

    def test_form_data_accepted(self, client):
        """Verify /ai_get_embedding accepts form data input."""
        mock_embedding = {"text": "form text", "embedding": [0.1], "status": "success"}
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.SearchService") as MockService:
                service_instance = MagicMock()
                service_instance.get_embedding.return_value = mock_embedding
                MockService.return_value = service_instance

                resp = client.post("/ai_get_embedding", data={
                    "search": "form text",
                }, headers=API_HEADERS)

        assert resp.status_code == 200
        service_instance.get_embedding.assert_called_once_with("form text")


# ---------------------------------------------------------------------------
# /website_save
# ---------------------------------------------------------------------------


class TestWebsiteSave:
    def test_rejects_content_change_when_embeddings_exist(self, client):
        existing = MagicMock(id=42, text="old", text_md="# Old", processing_status="EMBEDDING_EXIST")
        mock_session = MagicMock()
        mock_session.get.return_value = existing
        with patch("server.get_scoped_session", return_value=mock_session), \
                patch("library.document_editing.document_has_embeddings", return_value=True), \
                patch("server.DocumentService") as mock_service:
            resp = client.post("/website_save", data={
                "url": "https://example.com", "id": "42",
                "document_type": "webpage", "text_md": "# Changed",
            }, headers=API_HEADERS)

        assert resp.status_code == 409
        mock_service.return_value.save_document.assert_not_called()

    def test_update_existing_doc(self, client):
        mock_doc = MagicMock()
        mock_doc.id = 42
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.save_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.post("/website_save", data={
                    "url": "https://example.com",
                    "id": "42",
                    "processing_status": "URL_ADDED",
                    "document_type": "webpage",
                    "text": "new text",
                    "text_md": "# New text",
                    "title": "New Title",
                }, headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert "42" in data["message"]
        mock_service.save_document.assert_called_once()
        assert mock_service.save_document.call_args.kwargs["text_md"] == "# New text"

    def test_create_new_doc(self, client):
        mock_doc = MagicMock()
        mock_doc.id = 100
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.save_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.post("/website_save", data={
                    "url": "https://new.example.com",
                    "processing_status": "URL_ADDED",
                    "document_type": "link",
                    "title": "New Link",
                }, headers=API_HEADERS)

        assert resp.status_code == 200
        assert resp.get_json()["id"] == 100
        mock_service.save_document.assert_called_once()

    def test_error_handling(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.save_document.side_effect = Exception("DB error")
                MockDS.return_value = mock_service

                resp = client.post("/website_save", data={
                    "url": "https://example.com",
                    "id": "42",
                    "processing_status": "URL_ADDED",
                    "document_type": "webpage",
                }, headers=API_HEADERS)

        assert resp.status_code == 500
        data = resp.get_json()
        assert data["status"] == "error"
        mock_session.rollback.assert_called_once()

    def test_missing_url_returns_400(self, client):
        resp = client.post("/website_save", data={}, headers=API_HEADERS)
        assert resp.status_code == 400

    @pytest.mark.parametrize("outline", ["### Topic\n\nDescription.", ""])
    def test_save_outline_only(self, client, outline):
        session = MagicMock()
        session.get.return_value = None
        with patch("server.get_scoped_session", return_value=session), patch("server.DocumentService") as service:
            service.return_value.save_document.return_value.id = 42
            response = client.post("/website_save", data={
                "id": "42", "url": "https://www.youtube.com/watch?v=example", "outline_md": outline,
            }, headers=API_HEADERS)
        assert response.status_code == 200
        assert service.return_value.save_document.call_args.kwargs == {
            "url": "https://www.youtube.com/watch?v=example", "link_id": 42,
            "processing_status": None, "document_type": None, "outline_md": outline,
        }

    def test_only_sets_provided_attributes(self, client):
        mock_doc = MagicMock()
        mock_doc.id = 42
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.save_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.post("/website_save", data={
                    "url": "https://example.com",
                    "id": "42",
                    "processing_status": "URL_ADDED",
                    "document_type": "webpage",
                    "title": "Updated Title",
                    # 'text' is intentionally NOT submitted
                }, headers=API_HEADERS)

        assert resp.status_code == 200
        # Verify save_document was called with only provided attributes
        call_kwargs = mock_service.save_document.call_args
        assert "text" not in call_kwargs.kwargs


# ---------------------------------------------------------------------------
# /url_add
# ---------------------------------------------------------------------------


class TestUrlAdd:
    """/url_add delegates to DocumentIngestService.ingest() (result.document_id/.status/
    .missing_raw_html), then loads the document back via session.get(Document, id) to
    build the response — so tests must stub session.get(), not just the ingest call."""

    def test_duplicate_returns_existing_document_details(self, client):
        from library.document_ingest_service import IngestResult

        mock_session = MagicMock()
        existing_doc = MagicMock()
        existing_doc.id = 77
        mock_session.get.return_value = existing_doc
        with patch("server.get_scoped_session", return_value=mock_session), \
             patch("server.DocumentIngestService") as MockIngest, \
             patch("server.link_matching_feed_items_to_document"):
            MockIngest.return_value.ingest.return_value = IngestResult(
                document_id=77, status="already_exists", missing_raw_html=False,
            )
            resp = client.post("/url_add", json={
                "url": "https://example.com", "type": "webpage", "html": "<html>new</html>",
            }, headers=API_HEADERS, content_type="application/json")

        assert resp.status_code == 409
        assert resp.get_json() == {
            "status": "already_exists",
            "message": "Document already exists with ID: 77",
            "document_id": 77,
            "missing_raw_html": False,
            "existing_document_type": None,
        }

    def test_successful_add(self, client):
        from library.document_ingest_service import IngestResult

        mock_session = MagicMock()
        new_doc = MagicMock()
        new_doc.id = 100
        mock_session.get.return_value = new_doc
        with patch("server.get_scoped_session", return_value=mock_session), \
             patch("server.DocumentIngestService") as MockIngest, \
             patch("server.link_matching_feed_items_to_document"):
            mock_ingest = MagicMock()
            mock_ingest.ingest.return_value = IngestResult(document_id=100, status="added", missing_raw_html=False)
            MockIngest.return_value = mock_ingest

            resp = client.post("/url_add", json={
                "url": "https://example.com",
                "type": "link",
                "title": "Test Link",
            }, headers=API_HEADERS, content_type="application/json")

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["document_id"] == 100
        mock_ingest.ingest.assert_called_once()

    def test_missing_required_params(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentIngestService") as MockIngest:
                mock_ingest = MagicMock()
                mock_ingest.ingest.side_effect = ValueError("Missing required parameter(s): 'url' or 'type'")
                MockIngest.return_value = mock_ingest

                resp = client.post("/url_add", json={"url": "https://example.com"},
                                   headers=API_HEADERS, content_type="application/json")
        assert resp.status_code == 400
        data = resp.get_json()
        # Generic message — validation details are logged, not leaked to the client
        assert data["message"] == "Invalid request data"
        assert "Missing required" not in data["message"]

    def test_add_link_type(self, client):
        """Verify url_add for link type succeeds (no S3 upload for links)."""
        from library.document_ingest_service import IngestResult

        mock_session = MagicMock()
        new_doc = MagicMock()
        new_doc.id = 101
        mock_session.get.return_value = new_doc
        with patch("server.get_scoped_session", return_value=mock_session), \
             patch("server.DocumentIngestService") as MockIngest, \
             patch("server.link_matching_feed_items_to_document"):
            mock_ingest = MagicMock()
            mock_ingest.ingest.return_value = IngestResult(document_id=101, status="added", missing_raw_html=False)
            MockIngest.return_value = mock_ingest

            resp = client.post("/url_add", json={
                "url": "https://example.com/article",
                "type": "link",
                "title": "An Article",
                "source": "manual",
            }, headers=API_HEADERS, content_type="application/json")

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        mock_ingest.ingest.assert_called_once()


# ---------------------------------------------------------------------------
# /website_youtube_retry_captions
# ---------------------------------------------------------------------------


class TestWebsiteYoutubeRetryCaptions:
    def _mock_doc(self, document_type="youtube", processing_status="TEMPORARY_ERROR"):
        mock_doc = MagicMock()
        mock_doc.id = 9163
        mock_doc.url = "https://www.youtube.com/watch?v=abc123"
        mock_doc.document_type = document_type
        mock_doc.processing_status = processing_status
        mock_doc.language = "pl"
        mock_doc.chapter_list = None
        mock_doc.note = None
        mock_doc.discovery_source_name = "own"
        return mock_doc

    def test_retries_when_no_transcript_yet(self, client):
        mock_session = MagicMock()
        mock_doc = self._mock_doc()
        updated_doc = self._mock_doc(processing_status="NEED_MANUAL_REVIEW")
        updated_doc.processing_error_code = "NONE"
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service
                with patch("server.process_youtube_url", return_value=updated_doc) as mock_process:
                    resp = client.post("/website_youtube_retry_captions", data={"id": "9163"}, headers=API_HEADERS)

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["processing_status"] == "NEED_MANUAL_REVIEW"
        mock_process.assert_called_once_with(
            session=mock_session,
            youtube_url=mock_doc.url,
            language=mock_doc.language,
            chapter_list=mock_doc.chapter_list,
            note=mock_doc.note,
            source=mock_doc.discovery_source_name,
            webshare_api_key=ANY,
        )

    def test_rejects_non_youtube_document(self, client):
        mock_session = MagicMock()
        mock_doc = self._mock_doc(document_type="webpage")
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service

                resp = client.post("/website_youtube_retry_captions", data={"id": "9163"}, headers=API_HEADERS)

        assert resp.status_code == 400

    def test_rejects_when_transcript_already_exists(self, client):
        """A document already past NEED_TRANSCRIPTION has a transcript — retry
        must not risk overwriting reviewed text."""
        mock_session = MagicMock()
        mock_doc = self._mock_doc(processing_status="NEED_MANUAL_REVIEW")
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service
                with patch("server.process_youtube_url") as mock_process:
                    resp = client.post("/website_youtube_retry_captions", data={"id": "9163"}, headers=API_HEADERS)

        assert resp.status_code == 409
        mock_process.assert_not_called()

    def test_fetches_when_ready_for_embedding_but_text_is_empty(self, client):
        """A feed with a READY default state used to import videos with no transcript."""
        mock_session = MagicMock()
        mock_doc = self._mock_doc(processing_status="READY_FOR_EMBEDDING")
        mock_doc.text = ""
        updated_doc = self._mock_doc(processing_status="NEED_MANUAL_REVIEW")
        updated_doc.processing_error_code = "NONE"
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service
                with patch("server.process_youtube_url", return_value=updated_doc) as mock_process:
                    resp = client.post("/website_youtube_retry_captions", data={"id": "9163"}, headers=API_HEADERS)

        assert resp.status_code == 200
        mock_process.assert_called_once()

    def test_rejects_ready_for_embedding_when_text_exists(self, client):
        mock_session = MagicMock()
        mock_doc = self._mock_doc(processing_status="READY_FOR_EMBEDDING")
        mock_doc.text = "Istniejąca transkrypcja"
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = mock_doc
                MockDS.return_value = mock_service
                with patch("server.process_youtube_url") as mock_process:
                    resp = client.post("/website_youtube_retry_captions", data={"id": "9163"}, headers=API_HEADERS)

        assert resp.status_code == 409
        mock_process.assert_not_called()

    def test_not_found_returns_404(self, client):
        mock_session = MagicMock()
        with patch("server.get_scoped_session", return_value=mock_session):
            with patch("server.DocumentService") as MockDS:
                mock_service = MagicMock()
                mock_service.get_document.return_value = None
                MockDS.return_value = mock_service

                resp = client.post("/website_youtube_retry_captions", data={"id": "999"}, headers=API_HEADERS)

        assert resp.status_code == 404

    def test_missing_id_returns_400(self, client):
        resp = client.post("/website_youtube_retry_captions", data={}, headers=API_HEADERS)
        assert resp.status_code == 400


class TestWebsiteSaveYoutubeTranscriptGuard:
    def test_rejects_marking_youtube_ready_without_transcript(self, client):
        mock_session = MagicMock()
        existing = MagicMock()
        existing.document_type = "youtube"
        existing.text = ""
        existing.id = 9348
        mock_session.get.return_value = existing

        with patch("server.get_scoped_session", return_value=mock_session), \
             patch("library.document_editing.document_has_embeddings", return_value=False):
            resp = client.post("/website_save", data={
                "id": "9348",
                "url": "https://www.youtube.com/watch?v=test",
                "document_type": "youtube",
                "processing_status": "READY_FOR_EMBEDDING",
                "text": "",
            }, headers=API_HEADERS)

        assert resp.status_code == 409
        assert resp.get_json()["message"] == "YouTube document has no transcript. Fetch captions before marking it ready."


@pytest.mark.parametrize("endpoint", ["/website_list", "/website_list_neighbors"])
@pytest.mark.parametrize("types,states,expected_types,expected_states", [
    (None, None, None, None),
    ("ALL", "ALL", None, None),
    ("link", "URL_ADDED", ["link"], ["URL_ADDED"]),
    ("webpage,link", "URL_ADDED,NEED_MANUAL_REVIEW", ["webpage", "link"],
     ["URL_ADDED", "NEED_MANUAL_REVIEW"]),
    (",link, ,webpage,", ", URL_ADDED,,", ["link", "webpage"], ["URL_ADDED"]),
    (",,", "", [], []),
])
def test_csv_list_filters(client, endpoint, types, states, expected_types, expected_states):
    # Keep the real repository so both routes exercise parsing and SQL generation.
    session = MagicMock()
    session.execute.return_value.scalar.return_value = 0
    session.execute.return_value.all.return_value = []
    params = {}
    if types is not None:
        params["type"] = types
    if states is not None:
        params["processing_status"] = states
    with patch("server.get_scoped_session", return_value=session):
        response = client.get(endpoint, query_string={"document_id": 1, **params}, headers=API_HEADERS)
    assert response.status_code == 200
    for call in session.execute.call_args_list:
        stmt = call.args[0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        for column, values in [("document_type", expected_types), ("processing_status", expected_states)]:
            if values is None:
                assert f"documents.{column} =" not in sql
                assert f"documents.{column} IN" not in sql
            elif len(values) == 1:
                assert f"documents.{column} = '{values[0]}'" in sql
            else:
                assert f"documents.{column} IN" in sql
                for value in values:
                    assert f"'{value}'" in sql


@pytest.mark.parametrize("endpoint", ["/website_list", "/website_list_neighbors"])
@pytest.mark.parametrize("params", [{"type": "link,invalid"}, {"processing_status": "UNKNOWN"},
                                   {"type": "ALL,link"}])
def test_csv_list_invalid_filter_returns_400(client, endpoint, params):
    with patch("server.get_scoped_session", return_value=MagicMock()):
        response = client.get(endpoint, query_string={"document_id": 1, **params}, headers=API_HEADERS)
    assert response.status_code == 400


def test_csv_get_count_uses_same_filter():
    from library.document_repository import DocumentRepository

    session = MagicMock()
    session.execute.return_value.scalar.return_value = 2
    assert DocumentRepository(session).get_count("webpage,link") == 2
    sql = str(session.execute.call_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "documents.document_type IN ('webpage', 'link')" in sql


def test_feed_fetch_title_returns_title(authenticated_security_client):
    client, _ = authenticated_security_client
    with patch("library.feed_routes.validate_public_url"), patch(
        "library.feed_routes.fetch_feed_title", return_value="Google Cloud - DevOps"
    ) as fetch:
        response = client.post("/feed_sources/fetch_title", json={"url": " https://example.com/rss "},
                               headers={"x-api-key": "user"})
    assert response.status_code == 200
    assert response.json == {"title": "Google Cloud - DevOps"}
    fetch.assert_called_once_with({"type": "rss", "url": "https://example.com/rss"})


def test_feed_fetch_title_validates_input_and_url(authenticated_security_client):
    client, _ = authenticated_security_client
    headers = {"x-api-key": "user"}
    assert client.post("/feed_sources/fetch_title", json={}, headers=headers).status_code == 400
    assert client.post("/feed_sources/fetch_title", json={"type": "youtube_channel"}, headers=headers).status_code == 400
    assert client.post("/feed_sources/fetch_title", json={"url": "http://127.0.0.1:8200"}, headers=headers).status_code == 400


def test_feed_fetch_title_reports_feed_problems(authenticated_security_client):
    client, _ = authenticated_security_client
    with patch("library.feed_routes.validate_public_url"), patch(
        "library.feed_routes.fetch_feed_title", side_effect=ValueError("The feed has no title")
    ):
        assert client.post("/feed_sources/fetch_title", json={"url": "https://example.com/x"},
                           headers={"x-api-key": "user"}).status_code == 400
    with patch("library.feed_routes.validate_public_url"), patch(
        "library.feed_routes.fetch_feed_title", side_effect=RuntimeError("boom")
    ):
        assert client.post("/feed_sources/fetch_title", json={"url": "https://example.com/x"},
                           headers={"x-api-key": "user"}).status_code == 502


@pytest.mark.parametrize("method", ["post", "patch"])
@pytest.mark.parametrize("value", [True, False, None, 0, 1, "true", [], {}])
def test_feed_country_switch_api(authenticated_security_client, method, value):
    client, session = authenticated_security_client
    session.get.return_value = _feed_row("News")
    body = {"auto_detect_countries": value}
    if method == "post":
        body.update(name="News", type="youtube_channel", channel_id="UC123")
    with patch("library.feed_routes.get_scoped_session", return_value=session), patch(
        "library.feed_source_service.validate_public_url"
    ):
        response = getattr(client, method)("/feed_sources" + ("/1" if method == "patch" else ""),
                                           json=body, headers={"x-api-key": "user"})
    if isinstance(value, bool):
        assert response.status_code == (201 if method == "post" else 200)
        assert response.json["auto_detect_countries"] is value
        session.commit.assert_called_once()
    else:
        assert response.status_code == 400
        session.commit.assert_not_called()
