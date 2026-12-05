"""Stages of the text analysis (library/analysis_progress.py) and their endpoints."""

import datetime
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
flask = pytest.importorskip("flask")

from library import analysis_progress as ap  # noqa: E402
from library import chunk_review_routes as crr  # noqa: E402
from library.db.models import Document  # noqa: E402

CHAPTERED = "## Pierwszy\n\njeden akapit\n\ndrugi akapit\n\n## Drugi\n\ntekst\n\ndalej\n\n## Reklama\n\nkup"


def _session(positions=None, scalar=None):
    """``positions``: chapter positions stored per result model; ``scalar``: answer of the "was it run" queries."""
    sess = MagicMock()
    positions = positions or {}
    sess.scalars.side_effect = lambda stmt: positions.get(stmt.column_descriptions[0]["entity"].__name__, [])
    sess.scalar.return_value = scalar
    return sess


def _states(session, doc):
    return {stage["key"]: stage["state"] for stage in ap.analysis_progress(session, doc)}


def _doc(**kwargs):
    return Document(id=5, **kwargs)


def test_empty_document_has_everything_to_do():
    stages = ap.analysis_progress(_session(), _doc(text=""))

    assert [s["key"] for s in stages] == list(ap.STAGE_KEYS)
    assert {s["state"] for s in stages} == {"todo"}


def test_chapter_list_from_the_description_without_headings_is_partial():
    states = _states(_session(), _doc(text="sam tekst", chapter_list="0:00 Wstęp\n1:00 Dalej"))

    assert states["chapter_list"] == "partial"


def test_derived_stages_and_chapter_coverage_skip_advertisements():
    doc = _doc(
        text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"], tags="geopolityka,kraj-iran",
        entities_checked_at=datetime.datetime(2026, 12, 5),
    )
    states = _states(_session(positions={"DocumentTone": [1, 2], "DocumentTimePeriod": [2]}), doc)

    assert states == {
        "chapter_list": "done", "formatting": "done", "chapter_review": "todo", "countries": "done",
        "ner": "done", "time_periods": "partial", "events": "todo", "tones": "done",
    }


def test_a_run_that_found_nothing_is_partial():
    states = _states(_session(scalar=1), _doc(text=CHAPTERED))

    assert states["events"] == "partial"


def test_manual_mark_makes_a_stage_done_and_can_be_withdrawn():
    doc = _doc(text=CHAPTERED)
    ap.set_stage_mark(doc, "chapter_review", True)
    assert _states(_session(), doc)["chapter_review"] == "done"

    ap.set_stage_mark(doc, "chapter_review", False)
    assert doc.analysis_progress_marks is None


def test_unknown_stage_is_refused():
    with pytest.raises(ValueError):
        ap.set_stage_mark(_doc(), "nope", True)


@pytest.fixture
def client():
    app = flask.Flask(__name__)
    app.register_blueprint(crr.bp)
    return app.test_client()


def test_put_stores_the_mark(client, monkeypatch):
    doc = _doc(text=CHAPTERED)
    session = _session()
    session.get.return_value = doc
    monkeypatch.setattr(crr, "get_scoped_session", lambda: session)

    response = client.put("/document/5/analysis_progress/chapter_review", json={"done": True})

    assert response.status_code == 200
    assert "chapter_review" in doc.analysis_progress_marks
    session.commit.assert_called_once()


@pytest.mark.parametrize("url,body", [
    ("/document/5/analysis_progress/nope", {"done": True}),
    ("/document/5/analysis_progress/ner", {"done": "yes"}),
])
def test_put_refuses_bad_input(client, url, body):
    assert client.put(url, json=body).status_code == 400
