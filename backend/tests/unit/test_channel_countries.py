"""Per-channel caption country detection policy and persistence."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library.document_countries import detect_channel_countries
from library.db.models import FeedSource


def document(**values):
    return SimpleNamespace(**dict(dict(id=42, tags="topic", byline="MiXeD Channel", title="",
                                     text="Haiti. " * 6, text_md=None, chapter_types=None,
                                     country_llm_mode=None), **values))


@pytest.mark.parametrize("enabled", [False, True])
def test_channel_switch_controls_detection_and_commit(enabled):
    session = MagicMock()
    session.scalars.return_value.all.return_value = [SimpleNamespace(auto_detect_countries=enabled)]
    doc = document()
    with patch("library.app_settings.get_setting", return_value="none"), \
         patch("library.entity_service.apply_channel_glossary_text", side_effect=lambda s, i, t: t), \
         patch("library.country_detection_audit.record_detection") as audit:
        detect_channel_countries(session, doc)
    assert doc.tags == ("topic,kraj-haiti" if enabled else "topic")
    assert session.commit.call_count == int(enabled)
    assert audit.call_count == int(enabled)
    if enabled:
        assert audit.call_args.kwargs["trigger"] == "channel_captions"
    assert session.scalars.call_count == 1  # linked disabled feed must not use fallback


def test_fallback_matches_youtube_author_or_name_case_insensitively():
    session = MagicMock()
    session.scalars.side_effect = [SimpleNamespace(all=lambda: []),
                                  SimpleNamespace(all=lambda: [SimpleNamespace(auto_detect_countries=True)])]
    doc = document()
    with patch("library.document_countries.auto_detect_document_countries") as detect:
        detect_channel_countries(session, doc)
    detect.assert_called_once_with(session, doc, doc.text, trigger="channel_captions")
    query = session.scalars.call_args.args[0].compile()
    assert "lower(feed_sources.author_name)" in str(query)
    assert "lower(feed_sources.name)" in str(query)
    assert list(query.params.values()) == ["youtube_channel", "mixed channel", "mixed channel"]
    session.commit.assert_called_once()


@pytest.mark.parametrize("values", [{"tags": "topic,kraj-polska"}, {"text": "  "}])
def test_existing_countries_and_empty_text_skip_detection(values):
    session = MagicMock()
    session.scalars.return_value.all.return_value = [SimpleNamespace(auto_detect_countries=True)]
    with patch("library.document_countries.auto_detect_document_countries") as detect:
        detect_channel_countries(session, document(**values))
    detect.assert_not_called()
    session.commit.assert_not_called()


def test_channel_switch_column_default():
    column = FeedSource.__table__.c.auto_detect_countries
    assert column.nullable is False
    assert str(column.server_default.arg) == "false"
