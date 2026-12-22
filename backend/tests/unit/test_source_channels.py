"""Channel service and HTTP behavior, without a database."""

import re
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, g
from sqlalchemy.exc import IntegrityError

from library import source_channels as channels
from library.db.models import Document, SourceChannel
from library.document_service import DocumentService


def channel(**values):
    return SourceChannel(**{
        "id": 7, "source_id": 2, "platform": "spotify", "name": "Podcast", "external_id": None,
        "url": None, "is_paid": False, "subscribed": False, **values,
    })


@pytest.mark.parametrize("body", [None, [], {"foo": 1}, {"platform": []}, {"name": " "}, {"name": 3},
    {"url": "javascript:alert(1)"}, {"url": "https://"}, {"url": "https://[bad"}, {"url": 7},
    {"external_id": "x" * 201}, {"is_paid": 1}, {"subscribed": "false"}, {"platform": "unknown"}])
def test_invalid_fields(body):
    with pytest.raises(ValueError):
        channels.validate_fields(body, partial=True)


def test_required_and_optional_fields():
    with pytest.raises(ValueError):
        channels.validate_fields({"name": "Podcast"})
    assert channels.validate_fields({"platform": "spotify", "name": "Podcast", "url": ""}) == {
        "platform": "spotify", "name": "Podcast", "url": None,
    }
    assert channels.validate_fields({"subscribed": False}, partial=True) == {"subscribed": False}


@pytest.mark.parametrize("url,platform", [
    ("https://youtube.com/watch?v=x", "youtube"), ("https://www.youtube.com/x", "youtube"),
    ("https://m.youtube.com/x", "youtube"), ("https://youtu.be/x", "youtube"),
    ("https://OPEN.SPOTIFY.COM/episode/x", "spotify"), ("https://example.com/youtube.com", None),
    ("https://youtube.com.example.org/x", None), ("https://youtube.com@example.org/x", None),
    ("https://patronite.pl/x", None), ("https://[invalid", None),
])
def test_platform(url, platform):
    assert channels.platform_for_url(url) == platform


def test_external_id_wins_over_name():
    session = MagicMock()
    expected = channel(external_id="show1")
    session.scalars.return_value.first.return_value = expected
    assert channels.match_channel(session, "https://open.spotify.com/episode/x", "Other", "show1") is expected
    assert session.scalars.call_count == 1


@pytest.mark.parametrize("existing_id,expected_id", [(None, "show1"), ("original", "original")])
def test_name_fallback_learns_only_missing_id(existing_id, expected_id):
    session = MagicMock()
    expected = channel(external_id=existing_id)
    session.scalars.return_value.first.side_effect = [None, expected]
    assert channels.match_channel(session, "https://open.spotify.com/episode/x", "PODCAST", "show1") is expected
    assert expected.external_id == expected_id
    query = session.scalars.call_args.args[0].compile()
    assert "lower(source_channels.name)" in str(query)
    assert "podcast" in query.params.values()


def test_no_match_and_unsupported_platform():
    session = MagicMock()
    session.scalars.return_value.first.return_value = None
    assert channels.match_channel(session, "https://open.spotify.com/episode/x", "Unknown") is None
    session.reset_mock()
    assert channels.match_channel(session, "https://example.org", "Podcast", "show1") is None
    session.scalars.assert_not_called()


def test_count_uses_byline_and_exact_host():
    session = MagicMock()
    session.scalar.return_value = 3
    assert channels.channel_dict(session, channel(platform="youtube"))["document_count"] == 3
    query = session.scalar.call_args.args[0].compile()
    assert "lower(documents.byline)" in str(query)
    assert "podcast" in query.params.values()
    pattern = next(value for value in query.params.values() if isinstance(value, str) and value.startswith("^"))
    for host in channels.HOSTS["youtube"]:
        assert re.search(pattern, f"https://{host}/watch?v=x", re.I)
    for url in ("https://youtube.com.example.org/x", "https://example.org/youtube.com", "https://youtube.com@evil.org"):
        assert not re.search(pattern, url, re.I)
    session.reset_mock()
    assert channels.channel_dict(session, channel(platform="other"))["document_count"] == 0
    session.scalar.assert_not_called()


def test_sources_include_role_and_empty_channels():
    session = MagicMock()
    session.execute.return_value.all.return_value = [(SimpleNamespace(id=2, name="Source"), "host")]
    session.scalars.return_value.all.return_value = []
    assert channels.sources_for_person(session, 1) == [{"id": 2, "name": "Source", "role": "host", "channels": []}]


@pytest.mark.parametrize("paid,original,expected", [(True, False, True), (False, True, True), (False, False, False)])
def test_create_document_paywall(paid, original, expected):
    session = MagicMock()
    with patch.object(Document, "get_by_url", return_value=None), \
         patch.object(Document, "set_discovery_source"), patch.object(Document, "set_publisher_from_url"), \
         patch.object(channels, "match_channel", return_value=channel(is_paid=paid)) as match:
        doc = DocumentService(session).create_document(
            "https://open.spotify.com/episode/x", "movie", byline="Podcast", paywall=original,
            channel_external_id="show1",
        )
    assert doc.paywall is expected
    assert doc.byline == "Podcast"
    match.assert_called_once_with(session, doc.url, "Podcast", "show1")


def test_ingest_passes_channel_external_id():
    from library.document_ingest_service import DocumentIngestService, IngestRequest

    with patch("library.document_ingest_service.DocumentService") as service:
        service.return_value.create_document.return_value = SimpleNamespace(id=1)
        DocumentIngestService(MagicMock()).ingest(IngestRequest(
            url="https://open.spotify.com/episode/x", document_type="movie", channel_external_id="show1",
        ))
    assert service.return_value.create_document.call_args.kwargs["channel_external_id"] == "show1"


@pytest.mark.parametrize("metadata_available", [True, False])
def test_youtube_late_byline_inherits_paywall(metadata_available, tmp_path):
    from library.youtube_processing import process_youtube_url

    session = MagicMock()
    session.scalars.return_value.first.return_value = channel(platform="youtube", is_paid=True)
    doc = Document(url="https://www.youtube.com/watch?v=test123", byline=None, paywall=False,
                   processing_status="URL_ADDED", language="en")
    metadata = SimpleNamespace(
        valid=True, metadata_available=metadata_available, title="Episode", author="Podcast", url=doc.url,
        video_id="test123", text="", length_seconds=30, description="",
    )
    with patch.object(Document, "get_by_url", return_value=doc), \
         patch("library.youtube_processing.StalkerYoutubeFile", return_value=metadata), \
         patch("library.youtube_processing.fetch_channel_name", return_value="Podcast"):
        result = process_youtube_url(session, doc.url, cache_dir=str(tmp_path), skip_captions=True)
    assert result.byline == "Podcast"
    assert result.paywall is True
    session.commit.assert_called()


@pytest.fixture
def api(monkeypatch):
    from library import public_person_routes as routes
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    session = MagicMock()
    session.get.return_value = channel()
    session.scalar.return_value = 0
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)

    @app.before_request
    def auth():
        g.auth = SimpleNamespace(kind="user")

    return app.test_client(), session, app


def test_routes_create_patch_delete(api):
    client, session, _ = api
    response = client.post("/sources/2/channels", json={"platform": "spotify", "name": "Podcast"})
    assert response.status_code == 201
    assert response.json["channel"]["name"] == "Podcast"
    assert client.patch("/source_channels/7", json={"is_paid": True}).json["channel"]["is_paid"] is True
    assert client.delete("/source_channels/7").status_code == 200
    session.delete.assert_called_once()


@pytest.mark.parametrize("method,path,body", [
    ("get", "/persons/1/channels", None), ("post", "/sources/2/channels", {"platform": "spotify", "name": "X"}),
    ("patch", "/source_channels/7", {"is_paid": True}), ("delete", "/source_channels/7", None),
])
def test_unknown_ids(api, method, path, body):
    client, session, _ = api
    session.get.return_value = None
    assert getattr(client, method)(path, json=body).status_code == 404


def test_routes_validation_conflict_and_auth(api):
    client, session, app = api
    assert client.post("/sources/2/channels", json=[]).status_code == 400
    assert client.patch("/source_channels/7", json={"is_paid": "yes"}).status_code == 400
    error = Exception("unique")
    error.pgcode = "23505"
    session.flush.side_effect = IntegrityError("insert", {}, error)
    assert client.patch("/source_channels/7", json={"name": "Taken"}).status_code == 409
    session.rollback.assert_called_once()
    app.before_request_funcs[None] = [lambda: setattr(g, "auth", SimpleNamespace(kind="extension"))]
    assert client.post("/sources/2/channels", json={}).status_code == 403
    assert client.patch("/source_channels/7", json={}).status_code == 403
    assert client.delete("/source_channels/7").status_code == 403


def test_person_channels_response(api):
    client, session, _ = api
    session.execute.return_value.all.return_value = []
    assert client.get("/persons/1/channels").json == {"sources": []}


def test_creators_merge_authors_and_channel_hosts_once():
    session = MagicMock()
    session.execute.return_value.all.return_value = [
        (SimpleNamespace(id=1, canonical_name="Anna"), "host"),
        (SimpleNamespace(id=2, canonical_name="Jan"), "host"),
    ]
    with patch.object(channels, "get_document_authors", return_value=[{"person_id": 1, "name": "Anna"}]):
        result = channels.creators_for_document(session, SimpleNamespace(id=5, byline=" Podcast "))
    assert result == [{"id": 1, "name": "Anna", "role": "author"}, {"id": 2, "name": "Jan", "role": "host"}]
    query = str(session.execute.call_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "lower(source_channels.name) = 'podcast'" in query
    assert "'guest'" not in query


def test_creators_without_byline_skip_channel_lookup():
    session = MagicMock()
    with patch.object(channels, "get_document_authors", return_value=[]):
        assert channels.creators_for_document(session, SimpleNamespace(id=5, byline=None)) == []
    session.execute.assert_not_called()
