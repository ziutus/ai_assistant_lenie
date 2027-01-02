"""Sources a version of a stored document is built from."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")

from library.embedding_index_sources import Source, document_sources  # noqa: E402


def _sources(**fields):
    session = MagicMock()
    session.execute.return_value.all.return_value = []  # no chunk-built rows
    doc = SimpleNamespace(id=1, **{"document_type": "youtube", "text": None, "text_md": None, "summary": None,
                                   **fields})
    return document_sources(session, doc, "m")


def test_video_without_transcript_uses_its_description():
    assert _sources(summary="INFO: opis filmu") == [Source("INFO: opis filmu")]


def test_description_is_not_used_when_there_is_text():
    assert _sources(text="transkrypcja", summary="opis") == [Source("transkrypcja")]


def test_nothing_to_build_from():
    assert _sources() == [Source("")]
