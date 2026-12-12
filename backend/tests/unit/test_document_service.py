"""Unit tests for DocumentService (Story 32.1).

All tests use mocked sessions — no database required.
"""

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("sqlalchemy")

from library.document_service import DocumentService, ExistingDocumentError
from library.db.models import Document


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_session():
    """Return a mock SQLAlchemy session."""
    session = MagicMock()
    session.scalars.return_value.first.return_value = None
    return session


def _make_doc(**overrides):
    """Return a Document with safe defaults for testing."""
    defaults = {
        "url": "https://example.com",
        "document_type": "webpage",
        "processing_status": "URL_ADDED",
        "processing_error_code": "NONE",
        "id": 42,
    }
    defaults.update(overrides)
    doc = MagicMock(spec=Document)
    for k, v in defaults.items():
        setattr(doc, k, v)
    doc.dict.return_value = defaults
    return doc


# ---------------------------------------------------------------------------
# Tests: __init__
# ---------------------------------------------------------------------------


class TestDocumentServiceInit:
    def test_stores_session(self):
        session = _make_session()
        service = DocumentService(session)
        assert service.session is session

    def test_creates_repo(self):
        session = _make_session()
        service = DocumentService(session)
        assert service.repo is not None


# ---------------------------------------------------------------------------
# Tests: create_document
# ---------------------------------------------------------------------------


class TestCreateDocument:
    @patch("library.document_service.load_config")
    def test_duplicate_is_rejected_before_storage(self, mock_config):
        existing = _make_doc(text_raw="<html>stored</html>")
        session = _make_session()
        service = DocumentService(session)

        with patch.object(Document, "get_by_url", return_value=existing), \
             patch.object(service, "_store_file") as mock_store, \
             pytest.raises(ExistingDocumentError) as exc:
            service.create_document(
                url=existing.url, url_type="webpage", html="<html>new</html>",
            )

        assert exc.value.document is existing
        mock_store.assert_not_called()
        session.add.assert_not_called()

    @patch("library.document_service.load_config")
    def test_create_document_basic(self, mock_config):
        """Create a basic link document (no S3 storage)."""
        cfg = MagicMock()
        cfg.get.return_value = None  # no S3
        mock_config.return_value = cfg

        session = _make_session()
        service = DocumentService(session)

        service.create_document(url="https://example.com", url_type="link", title="Test")

        session.add.assert_called_once()
        session.commit.assert_called_once()

    @patch("library.document_service.load_config")
    def test_create_document_missing_url(self, mock_config):
        """Raise ValueError when url is missing."""
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(ValueError, match="Missing required"):
            service.create_document(url="", url_type="link")

    @patch("library.document_service.load_config")
    def test_create_document_missing_type(self, mock_config):
        """Raise ValueError when url_type is missing."""
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(ValueError, match="Missing required"):
            service.create_document(url="https://example.com", url_type="")

    @patch("library.document_service.load_config")
    def test_create_document_webpage_with_local_storage(self, mock_config):
        """Webpage type triggers file storage (local when no S3 bucket)."""
        cfg = MagicMock()
        cfg.get.return_value = None  # no S3
        mock_config.return_value = cfg

        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="https://example.com",
                url_type="webpage",
                text="some text",
                html="<p>hi</p>",
            )
            assert mock_store.call_count == 2  # text + html

    @patch("library.document_service.load_config")
    def test_create_document_webpage_no_html(self, mock_config):
        """Webpage with text but no html — only one file stored."""
        cfg = MagicMock()
        cfg.get.return_value = None
        mock_config.return_value = cfg

        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="https://example.com",
                url_type="webpage",
                text="some text",
            )
            assert mock_store.call_count == 1

    @patch("library.document_service.load_config")
    def test_create_social_media_post_keeps_plain_text_without_html_storage(self, mock_config):
        """Social posts are stored as document text, not as noisy webpage HTML."""
        cfg = MagicMock()
        cfg.get.return_value = None
        mock_config.return_value = cfg

        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="https://www.facebook.com/page/posts/pfbid123",
                url_type="social_media_post",
                text="Gra w lewary",
                external_uuid="legacy-social-uuid",
                byline="Frontiersman",
                social_platform="facebook",
                original_id="pfbid123",
            )

        doc = session.add.call_args.args[0]
        assert doc.text == "Gra w lewary"
        assert doc.text_raw == "Gra w lewary"
        assert doc.byline == "Frontiersman"
        assert doc.social_platform == "facebook"
        assert doc.original_id == "pfbid123"
        assert doc.uuid == "legacy-social-uuid"
        assert doc.requires_login is True
        mock_store.assert_not_called()

    @patch("library.document_service.load_config")
    def test_create_movie_with_captured_transcript_goes_to_review(self, mock_config):
        """A Spotify transcript sent by the extension is stored like YouTube captions."""
        mock_config.return_value = MagicMock()
        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="https://open.spotify.com/episode/3S9TY2QwtIdQEEsSwymkl2",
                url_type="movie",
                text="## Wstęp\n\nDzień dobry.",
                byline="Na Wschód od Bliskiego Wschodu",
                chapter_list="0:10 Wstęp",
            )

        doc = session.add.call_args.args[0]
        assert doc.text == "## Wstęp\n\nDzień dobry."
        assert doc.text_raw == "## Wstęp\n\nDzień dobry."
        assert doc.processing_status == "NEED_MANUAL_REVIEW"
        assert doc.chapter_list == "0:10 Wstęp"
        mock_store.assert_not_called()

    @pytest.mark.parametrize(("url", "marked_episode", "expected"), [
        ("https://open.spotify.com/episode/abc", (11334,), True),
        ("https://open.spotify.com/episode/abc", None, False),
        ("https://www.youtube.com/watch?v=abc", (11334,), False),
    ])
    @patch("library.document_service.load_config")
    def test_spotify_episode_inherits_paywall_of_its_show(self, mock_config, url, marked_episode, expected):
        mock_config.return_value = MagicMock()
        session = _make_session()
        session.execute.return_value.first.return_value = marked_episode

        DocumentService(session).create_document(
            url=url, url_type="movie", text="Tekst.", byline="Na Wschód od Bliskiego Wschodu")

        assert session.add.call_args.args[0].paywall is expected

    @patch("library.document_service.load_config")
    def test_create_email_keeps_plain_text_without_html_storage(self, mock_config):
        """Email content is captured by the browser and must not be treated as a webpage."""
        mock_config.return_value = MagicMock()
        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="gmail://thread-abc123",
                url_type="email",
                text="Treść prywatnej wiadomości",
                html="<div>Nie zapisuj HTML Gmaila</div>",
                title="Temat wiadomości",
                byline="Nadawca",
                original_id="thread-abc123",
            )

        doc = session.add.call_args.args[0]
        assert doc.document_type == "email"
        assert doc.text == "Treść prywatnej wiadomości"
        assert doc.text_raw == "Treść prywatnej wiadomości"
        assert doc.document_length == len("Treść prywatnej wiadomości")
        assert doc.requires_login is True
        assert doc.original_id == "thread-abc123"
        mock_store.assert_not_called()

    def test_replace_email_images_keeps_only_http_urls(self):
        session = _make_session()
        service = DocumentService(session)

        with patch("library.document_images.replace_document_images") as replace_images:
            service.replace_email_images(42, [
                {"position": 3, "url": "https://cdn.example.test/chart.png", "alt_text": "Wykres"},
                {"position": 4, "url": "javascript:alert(1)", "alt_text": "nie"},
            ])

        replace_images.assert_called_once_with(session, 42, [{
            "url": "https://cdn.example.test/chart.png", "alt": "Wykres", "position": 3,
        }])
        session.commit.assert_called_once()

    @patch("library.tracking_urls.resolve_tracking_url")
    def test_create_email_normalizes_tracking_links(self, resolve_url):
        resolve_url.return_value = "https://incidentimpact.com/"
        session = _make_session()
        service = DocumentService(session)
        tracking_url = "https://click.example.com/redirect"

        service.create_document(
            url="gmail://message-2", url_type="email",
            text=f"Incident Impact ({tracking_url})",
        )

        doc = session.add.call_args.args[0]
        assert doc.text == "Incident Impact (https://incidentimpact.com/)"

    @patch("library.tracking_urls.resolve_tracking_url", return_value="https://incidentimpact.com/")
    def test_normalize_existing_email_tracking_links_without_replacing_other_text(self, _resolve_url):
        session = _make_session()
        service = DocumentService(session)
        doc = MagicMock(spec=Document)
        doc.document_type = "email"
        doc.text = "Incident Impact (https://click.example.com/redirect)"
        doc.text_raw = doc.text

        assert service.normalize_email_tracking_links(doc) is True
        assert doc.text == "Incident Impact (https://incidentimpact.com/)"
        assert doc.document_length == len(doc.text)
        session.commit.assert_called_once()

    @patch("library.email_footer_rules.apply_footer_rule", return_value="Newsletter body")
    def test_reimported_email_applies_footer_rule_without_changing_raw_text(self, apply_rule):
        session = _make_session()
        service = DocumentService(session)
        doc = MagicMock(spec=Document)
        doc.document_type = "email"
        doc.email_sender = "news@example.com"
        doc.text = "Newsletter body\nFooter"
        doc.text_raw = "Newsletter body\nFooter"

        assert service.apply_email_footer_rule(doc) is True
        apply_rule.assert_called_once_with(session, "news@example.com", "Newsletter body\nFooter")
        assert doc.text == "Newsletter body"
        assert doc.text_raw == "Newsletter body\nFooter"
        assert doc.document_length == len("Newsletter body")
        session.commit.assert_called_once()

    @patch("library.document_service.storage_from_config")
    @patch("library.document_service.load_config")
    def test_create_document_with_s3(self, mock_config, mock_storage_from_config):
        """Configured object storage is passed to every stored webpage part."""
        cfg = MagicMock()
        mock_config.return_value = cfg
        storage = MagicMock()
        mock_storage_from_config.return_value = storage

        session = _make_session()
        service = DocumentService(session)

        with patch.object(service, "_store_file") as mock_store:
            service.create_document(
                url="https://example.com",
                url_type="webpage",
                text="text content",
                html="<p>html</p>",
            )

            assert mock_store.call_count == 2
            for call in mock_store.call_args_list:
                assert call.kwargs["storage"] is storage

    @patch("library.document_service.load_config")
    def test_create_document_invalid_type(self, mock_config):
        """Invalid document type raises ValueError (from set_document_type)."""
        cfg = MagicMock()
        cfg.get.return_value = None
        mock_config.return_value = cfg

        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(ValueError):
            service.create_document(url="https://example.com", url_type="invalid_type")


# ---------------------------------------------------------------------------
# Tests: save_document
# ---------------------------------------------------------------------------


class TestSaveDocument:
    @pytest.mark.parametrize("outline", ["### Temat\n\nOpis tematu.", ""])
    def test_outline_update_preserves_transcript_and_chapters(self, outline):
        session = _make_session()
        doc = _make_doc(
            document_type="youtube", text="Original transcript", summary="Summary",
            chapter_list="0:00 Introduction", outline_md="Old outline",
        )
        with patch.object(Document, "get_by_id", return_value=doc):
            result = DocumentService(session).save_document(
                url=doc.url, link_id=42, outline_md=outline,
            )
        assert result.outline_md == outline
        assert result.text == "Original transcript"
        assert result.summary == "Summary"
        assert result.chapter_list == "0:00 Introduction"
        session.commit.assert_called_once()

    def test_omitted_outline_is_preserved(self):
        session = _make_session()
        doc = _make_doc(document_type="youtube", outline_md="Existing outline")
        with patch.object(Document, "get_by_id", return_value=doc):
            DocumentService(session).save_document(url=doc.url, link_id=42, title="New title")
        assert doc.outline_md == "Existing outline"

    def test_webpage_markdown_is_canonical_and_plain_text_is_derived(self):
        session = _make_session()
        doc = _make_doc()
        doc.document_type = "webpage"

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            service.save_document(
                url="https://example.com", link_id=42,
                document_type="webpage", text="stale plain text",
                text_md="# Heading\n\nArticle body",
            )

        assert doc.text_md == "# Heading\n\nArticle body"
        assert doc.text == "Heading\n\nArticle body"
        assert doc.document_length == len(doc.text_md)
        assert doc.quality is None

    @pytest.mark.parametrize("submitted", [
        "# Heading\n\nArticle body",          # identical
        "# Heading\r\n\r\nArticle body",      # browser/DB differ in line endings only
        "# Heading\n\nArticle body\n",        # trailing newline only
    ])
    def test_save_without_visible_change_keeps_entity_check_marker(self, submitted):
        session = _make_session()
        checked = object()
        doc = _make_doc(text_md="# Heading\r\n\r\nArticle body", text="Heading\r\n\r\nArticle body",
                        entities_checked_at=checked, ner_unavailable_at=None)

        with patch.object(Document, "get_by_id", return_value=doc):
            DocumentService(session).save_document(
                url="https://example.com", link_id=42,
                document_type="webpage", text_md=submitted,
            )

        assert doc.entities_checked_at is checked

    def test_save_with_edited_text_clears_entity_check_marker(self):
        session = _make_session()
        doc = _make_doc(text_md="# Heading\n\nArticle body", text="Heading\n\nArticle body",
                        entities_checked_at=object(), ner_unavailable_at=None)

        with patch.object(Document, "get_by_id", return_value=doc):
            DocumentService(session).save_document(
                url="https://example.com", link_id=42,
                document_type="webpage", text_md="# Heading\n\nArticle body, edited",
            )

        assert doc.entities_checked_at is None

    def test_legacy_webpage_plain_text_is_promoted_to_markdown(self):
        session = _make_session()
        doc = _make_doc()
        doc.document_type = "webpage"

        with patch.object(Document, "get_by_id", return_value=doc):
            DocumentService(session).save_document(
                url="https://example.com", link_id=42,
                document_type="webpage", text="Legacy article", text_md="",
            )

        assert doc.text_md == "Legacy article"
        assert doc.text == "Legacy article"

    def test_save_existing_by_id(self):
        """Save updates an existing document found by ID."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            result = service.save_document(url="https://example.com", link_id=42, title="New Title")

        assert result is doc
        session.commit.assert_called_once()

    def test_save_existing_by_url(self):
        """Save updates an existing document found by URL."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=None), \
             patch.object(Document, "get_by_url", return_value=doc):
            service = DocumentService(session)
            result = service.save_document(url="https://example.com", title="Updated")

        assert result is doc

    def test_save_creates_new_when_not_found(self):
        """Save creates a new document when not found by id or url."""
        session = _make_session()

        with patch.object(Document, "get_by_id", return_value=None), \
             patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            service.save_document(url="https://new.example.com")

        session.add.assert_called_once()
        session.commit.assert_called_once()

    def test_save_missing_url(self):
        """Raise ValueError when url is empty."""
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(ValueError, match="Missing data"):
            service.save_document(url="")

    def test_save_with_document_type(self):
        """Save with document_type calls set_document_type."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            service.save_document(url="https://example.com", link_id=42, document_type="link")

        doc.set_document_type.assert_called_once_with("link")

    def test_save_with_invalid_document_type(self):
        """Save with invalid document_type raises ValueError."""
        session = _make_session()
        doc = _make_doc()
        doc.set_document_type.side_effect = ValueError("invalid type")

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            with pytest.raises(ValueError):
                service.save_document(url="https://example.com", link_id=42, document_type="invalid")

    def test_save_with_state_transition(self):
        """Save with processing_status calls set_processing_status."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            service.save_document(url="https://example.com", link_id=42, processing_status="NEED_MANUAL_REVIEW")

        doc.set_processing_status.assert_called_once_with("NEED_MANUAL_REVIEW")


# ---------------------------------------------------------------------------
# Tests: delete_document
# ---------------------------------------------------------------------------


class TestDeleteDocument:
    def test_delete_existing(self):
        """Delete an existing document returns True."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc):
            service = DocumentService(session)
            result = service.delete_document(42)

        assert result is True
        session.delete.assert_called_once_with(doc)
        session.commit.assert_called_once()

    def test_delete_not_found(self):
        """Delete a non-existent document returns False."""
        session = _make_session()

        with patch.object(Document, "get_by_id", return_value=None):
            service = DocumentService(session)
            result = service.delete_document(999)

        assert result is False
        session.delete.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: get_document
# ---------------------------------------------------------------------------


class TestGetDocument:
    def test_get_existing(self):
        """Get an existing document with neighbors."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc) as mock_get:
            service = DocumentService(session)
            result = service.get_document(42)

        assert result is doc
        mock_get.assert_called_once_with(session, 42, reach=True)

    def test_get_not_found(self):
        """Get a non-existent document returns None."""
        session = _make_session()

        with patch.object(Document, "get_by_id", return_value=None):
            service = DocumentService(session)
            result = service.get_document(999)

        assert result is None

    def test_get_without_reach(self):
        """Get document without neighbor population."""
        session = _make_session()
        doc = _make_doc()

        with patch.object(Document, "get_by_id", return_value=doc) as mock_get:
            service = DocumentService(session)
            service.get_document(42, reach=False)

        mock_get.assert_called_once_with(session, 42, reach=False)


# ---------------------------------------------------------------------------
# Tests: download_and_parse
# ---------------------------------------------------------------------------


class TestDownloadAndParse:
    @patch("library.document_service.webpage_raw_parse")
    @patch("library.document_service.download_raw_html")
    def test_download_success(self, mock_download, mock_parse):
        """Successful download returns parsed content dict."""
        mock_download.return_value = "<html>content</html>"
        mock_result = MagicMock()
        mock_result.text = "parsed text"
        mock_result.title = "Page Title"
        mock_result.summary = "Summary"
        mock_result.language = "en"
        mock_parse.return_value = mock_result

        session = _make_session()
        service = DocumentService(session)
        result = service.download_and_parse("https://example.com")

        assert result["text"] == "parsed text"
        assert result["title"] == "Page Title"
        assert result["summary"] == "Summary"
        assert result["language"] == "en"

    @patch("library.document_service.download_raw_html")
    def test_download_empty_response(self, mock_download):
        """Raise RuntimeError when download returns empty."""
        mock_download.return_value = None

        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(RuntimeError, match="empty response"):
            service.download_and_parse("https://example.com")


# ---------------------------------------------------------------------------
# Tests: clean_text
# ---------------------------------------------------------------------------


class TestCleanText:
    @patch("library.document_service.webpage_text_clean")
    def test_clean_delegates(self, mock_clean):
        """clean_text delegates to webpage_text_clean."""
        mock_clean.return_value = "cleaned text"

        session = _make_session()
        service = DocumentService(session)
        result = service.clean_text("https://example.com", "raw text")

        assert result == "cleaned text"
        mock_clean.assert_called_once_with("https://example.com", "raw text")


# ---------------------------------------------------------------------------
# Tests: split_for_embedding
# ---------------------------------------------------------------------------


class TestSplitForEmbedding:
    @patch("library.document_service.split_text_for_embedding")
    @patch("library.document_service.chapters_text_to_list")
    def test_split_with_chapters(self, mock_chapters, mock_split):
        """split_for_embedding passes chapter titles to split function."""
        mock_chapters.return_value = [{"title": "Ch1"}, {"title": "Ch2"}]
        mock_split.return_value = ["chunk1", "chunk2"]

        session = _make_session()
        service = DocumentService(session)
        result = service.split_for_embedding("long text", "chapter data")

        assert result == ["chunk1", "chunk2"]
        mock_chapters.assert_called_once_with("chapter data")
        mock_split.assert_called_once_with("long text", ["Ch1", "Ch2"])

    @patch("library.document_service.split_text_for_embedding")
    @patch("library.document_service.chapters_text_to_list")
    def test_split_no_chapters(self, mock_chapters, mock_split):
        """split_for_embedding works without chapters."""
        mock_chapters.return_value = []
        mock_split.return_value = ["single chunk"]

        session = _make_session()
        service = DocumentService(session)
        result = service.split_for_embedding("text", None)

        assert result == ["single chunk"]
        mock_chapters.assert_called_once_with(None)
        mock_split.assert_called_once_with("text", [])


# ---------------------------------------------------------------------------
# Tests: _store_file (private, but critical)
# ---------------------------------------------------------------------------


class TestFillMissingSourceHtml:
    def test_rejects_document_that_already_has_raw_html(self):
        session = _make_session()
        existing = _make_doc(text_raw="<html>stored</html>")
        service = DocumentService(session)

        with patch.object(Document, "get_by_url", return_value=existing), \
             pytest.raises(ValueError, match="already has raw HTML"):
            service.fill_missing_source_html(
                url=existing.url, html="<html>new</html>",
            )

        session.commit.assert_not_called()

    def test_rejects_unknown_url(self):
        session = _make_session()
        service = DocumentService(session)

        with patch.object(Document, "get_by_url", return_value=None), \
             pytest.raises(ValueError, match="does not exist"):
            service.fill_missing_source_html(
                url="https://example.com/missing", html="<html>new</html>",
            )


class TestStoreFile:
    def test_store_s3(self):
        """S3 storage calls put_object."""
        s3_client = MagicMock()
        session = _make_session()
        service = DocumentService(session)

        service._store_file("uid123", "txt", "content", True, s3_client, "my-bucket")

        s3_client.put_object.assert_called_once_with(Bucket="my-bucket", Key="uid123.txt", Body="content")

    def test_store_s3_failure(self):
        """S3 upload failure raises RuntimeError."""
        s3_client = MagicMock()
        s3_client.put_object.side_effect = Exception("S3 error")
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(RuntimeError, match="Failed to upload"):
            service._store_file("uid123", "txt", "content", True, s3_client, "my-bucket")

    @patch("builtins.open", create=True)
    @patch("library.document_service.os.makedirs")
    def test_store_local(self, mock_makedirs, mock_open):
        """Local storage writes file to /app/data/."""
        session = _make_session()
        service = DocumentService(session)

        service._store_file("uid123", "html", "<p>hi</p>", False, None, None)

        mock_makedirs.assert_called_once_with("/app/data", exist_ok=True)
        mock_open.assert_called_once_with("/app/data/uid123.html", "w", encoding="utf-8")

    @patch("builtins.open", side_effect=OSError("disk full"))
    @patch("library.document_service.os.makedirs")
    def test_store_local_failure(self, mock_makedirs, mock_open):
        """Local storage failure raises RuntimeError."""
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(RuntimeError, match="Failed to save"):
            service._store_file("uid123", "txt", "content", False, None, None)


# ---------------------------------------------------------------------------
# Tests: import_document
# ---------------------------------------------------------------------------


class TestImportDocument:
    def test_import_new_document(self):
        """Import a new document — returns (doc, 'added')."""
        session = _make_session()
        service = DocumentService(session)

        with patch.object(Document, "get_by_url", return_value=None):
            doc, status = service.import_document(
                url="https://example.com/article",
                document_type="link",
                title="Test Article",
                language="pl",
                source="unknow.news",
            )

        assert status == "added"
        assert doc.url == "https://example.com/article"
        session.add.assert_called_once()
        session.commit.assert_called_once()

    def test_import_duplicate_skipped(self):
        """Import existing URL — returns (existing, 'skipped')."""
        session = _make_session()
        existing_doc = _make_doc(url="https://example.com/dup")

        with patch.object(Document, "get_by_url", return_value=existing_doc):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/dup",
                document_type="link",
            )

        assert status == "skipped"
        assert doc is existing_doc
        session.add.assert_not_called()

    def test_import_with_text_and_html(self):
        """Import with text/html sets content directly on model (no S3)."""
        session = _make_session()

        with patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/page",
                document_type="webpage",
                text="some text content",
                text_raw="<p>html content</p>",
            )

        assert status == "added"
        assert doc.text == "some text content"
        assert doc.text_raw == "<p>html content</p>"

    def test_import_custom_processing_status(self):
        """Import with custom processing_status sets it correctly."""
        session = _make_session()

        with patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/ready",
                document_type="link",
                processing_status="READY_FOR_EMBEDDING",
            )

        assert status == "added"

    def test_import_default_state_url_added(self):
        """Import without processing_status defaults to URL_ADDED."""
        session = _make_session()

        with patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/default",
                document_type="link",
            )

        assert status == "added"

    def test_import_missing_url_raises(self):
        """Import with empty url raises ValueError."""
        session = _make_session()
        service = DocumentService(session)

        with pytest.raises(ValueError, match="Missing required"):
            service.import_document(url="", document_type="link")

    def test_import_various_metadata(self):
        """Import with all metadata fields sets them on the document."""
        session = _make_session()

        with patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/full",
                document_type="webpage",
                title="Full Title",
                language="en",
                source="feed",
                note="some note",
                uuid="abc-123",
                chapter_list=True,
                summary="A summary",
                paywall=True,
                published_on="2026-01-01",
                collection_id=7,
                ai_summary_needed=True,
            )

        assert status == "added"
        assert doc.title == "Full Title"
        assert doc.language == "en"
        assert doc.discovery_source is not None  # resolved via DiscoverySource.ensure (mock session)
        assert doc.note == "some note"
        assert doc.uuid == "abc-123"
        assert doc.summary == "A summary"
        assert doc.paywall is True
        assert doc.collection_id == 7

    def test_import_skip_if_exists_false(self):
        """Import with skip_if_exists=False creates even if URL exists."""
        session = _make_session()
        existing_doc = _make_doc(url="https://example.com/dup2")

        with patch.object(Document, "get_by_url", return_value=existing_doc) as mock_get:
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/dup2",
                document_type="link",
                skip_if_exists=False,
            )

        assert status == "added"
        mock_get.assert_not_called()
        session.add.assert_called_once()

    def test_import_none_metadata_ignored(self):
        """Import ignores None metadata values."""
        session = _make_session()

        with patch.object(Document, "get_by_url", return_value=None):
            service = DocumentService(session)
            doc, status = service.import_document(
                url="https://example.com/none",
                document_type="link",
                title=None,
                note=None,
            )

        assert status == "added"


class TestPromoteLinkToWebpage:
    def test_commits_once_and_enqueues_prepare_job(self):
        session = _make_session()
        link_doc = _make_doc(document_type="link", text_md=None)
        # After the commit the method re-fetches a correctly-typed instance
        # (the pre-flip LinkDocument cannot be reloaded against a webpage row).
        webpage_doc = _make_doc(document_type="webpage", text_md=None)

        with (
            patch.object(Document, "get_by_id", side_effect=[link_doc, webpage_doc]),
            patch("library.document_promotion.promote_link_to_webpage") as core,
            patch("library.document_processing_service.ensure_document_prepare_job") as ensure_job,
            patch.object(DocumentService, "_get_storage", return_value=MagicMock()),
        ):
            ensure_job.return_value = MagicMock(id="job-9")
            result = DocumentService(session).promote_link_to_webpage(42, html="<p>x</p>")

        core.assert_called_once()
        session.commit.assert_called_once()
        ensure_job.assert_called_once_with(session, webpage_doc)
        assert result.document_type == "webpage"
        assert result.processing_job_id == "job-9"
        assert result.already_webpage is False

    def test_skips_job_when_text_md_present(self):
        session = _make_session()
        doc = _make_doc(document_type="webpage", text_md="already here")

        with (
            patch.object(Document, "get_by_id", return_value=doc),
            patch("library.document_promotion.promote_link_to_webpage"),
            patch("library.document_processing_service.ensure_document_prepare_job") as ensure_job,
            patch.object(DocumentService, "_get_storage", return_value=MagicMock()),
        ):
            result = DocumentService(session).promote_link_to_webpage(42)

        ensure_job.assert_not_called()
        assert result.already_webpage is True
        assert result.processing_job_id is None

    def test_missing_document_raises_value_error(self):
        with patch.object(Document, "get_by_id", return_value=None):
            with pytest.raises(ValueError):
                DocumentService(_make_session()).promote_link_to_webpage(999)
@pytest.mark.parametrize("existing_type,platform", [("webpage", "linkedin"), ("social_media_post", "facebook")])
def test_replace_social_post_rejects_other_document_types(existing_type, platform):
    session = MagicMock()
    doc = _make_doc(document_type=existing_type, social_platform=platform)
    with patch.object(Document, "get_by_url", return_value=doc):
        with pytest.raises(ValueError, match="existing LinkedIn"):
            DocumentService(session).replace_social_post(doc.url, "new capture")
    session.commit.assert_not_called()


def test_replace_social_post_invalidates_derived_content_and_preserves_metadata():
    session = MagicMock()
    doc = _make_doc(document_type="social_media_post", social_platform="linkedin",
                    text="old", title="Keep title", note="Keep note", embeddings=["old vector"])
    with patch.object(Document, "get_by_url", return_value=doc):
        result = DocumentService(session).replace_social_post(doc.url, "Post\n\nComments")
    assert result is doc
    assert doc.text == doc.text_raw == "Post\n\nComments"
    assert doc.document_length == len(doc.text)
    assert doc.embeddings == []
    assert doc.summary is None
    assert doc.entities_checked_at is None
    assert doc.reviewed_at is None
    assert doc.title == "Keep title"
    assert doc.note == "Keep note"
    doc.set_processing_status.assert_called_once_with("URL_ADDED")
    session.commit.assert_called_once()


def test_replace_social_post_identical_capture_does_not_invalidate_analysis():
    session = MagicMock()
    doc = _make_doc(document_type="social_media_post", social_platform="linkedin", text="same")
    with patch.object(Document, "get_by_url", return_value=doc):
        DocumentService(session).replace_social_post(doc.url, "same")
    session.commit.assert_not_called()
    doc.set_processing_status.assert_not_called()


@pytest.mark.parametrize("text", ["", "  ", None])
def test_replace_social_post_requires_nonempty_text(text):
    session = MagicMock()
    with pytest.raises(ValueError, match="text is required"):
        DocumentService(session).replace_social_post("https://www.linkedin.com/post", text)
    session.commit.assert_not_called()


def test_replace_social_post_requires_existing_document():
    with patch.object(Document, "get_by_url", return_value=None):
        with pytest.raises(ValueError, match="existing LinkedIn"):
            DocumentService(MagicMock()).replace_social_post("https://www.linkedin.com/post", "new")
