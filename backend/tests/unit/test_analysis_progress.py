"""Stages of the text analysis (library/analysis_progress.py) and their endpoints."""

import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
flask = pytest.importorskip("flask")

from library import analysis_progress as ap  # noqa: E402
from library import chunk_review_routes as crr  # noqa: E402
from library.db.models import Document  # noqa: E402

CHAPTERED = "## Pierwszy\n\njeden akapit\n\ndrugi akapit\n\n## Drugi\n\ntekst\n\ndalej\n\n## Reklama\n\nkup"


class _Rows(list):
    def first(self):
        return self[0] if self else None


def _session(positions=None, scalar=None, chunks=()):
    """``positions``: values per queried model; ``scalar``: answer of the single-value queries; ``chunks``: rows."""
    sess = MagicMock()
    positions = positions or {}
    sess.scalars.side_effect = lambda stmt: _Rows(positions.get(stmt.column_descriptions[0]["entity"].__name__, []))
    sess.execute.return_value.all.return_value = list(chunks)
    sess.scalar.return_value = scalar
    return sess


def _chunk(chunk_id, kind="TEMAT", status="approved"):
    return SimpleNamespace(id=chunk_id, type=kind, status=status)


def _states(session, doc):
    return {stage["key"]: stage["state"] for stage in ap.analysis_progress(session, doc)}


def _doc(**kwargs):
    return Document(id=5, **kwargs)


def test_empty_document_has_everything_to_do():
    stages = ap.analysis_progress(_session(), _doc(text=""))

    assert [s["key"] for s in stages] == [key for key in ap.STAGE_KEYS if key != "cleanup"]
    assert {s["state"] for s in stages} == {"todo"}


def test_chapter_list_from_the_description_without_headings_is_partial():
    states = _states(_session(), _doc(text="sam tekst", chapter_list="0:00 Wstęp\n1:00 Dalej"))

    assert states["chapter_list"] == "partial"


def test_formatting_is_blocked_until_the_text_has_chapters():
    blocked = {s["key"]: s["blocked_reason"] for s in ap.analysis_progress(_session(), _doc(text="sam tekst bez nagłówków"))}
    assert blocked["formatting"]
    assert [key for key, reason in blocked.items() if reason] == ["formatting"]
    open_ = {s["key"]: s["blocked_reason"] for s in ap.analysis_progress(_session(), _doc(text=CHAPTERED))}
    assert not any(open_.values())


def test_stage_order_settles_chapter_boundaries_before_formatting():
    keys = list(ap.STAGE_KEYS)
    assert keys[:6] == ["metadata", "cleanup", "chapter_list", "chapter_review", "formatting", "spellcheck"]
    assert len(ap.stage_keys(_doc())) == 15


def test_webpage_has_cleanup_instead_of_the_transcript_stages():
    doc = _doc(document_type="webpage", text="")

    assert [s["key"] for s in ap.analysis_progress(_session(), doc)] == [
        "metadata", "cleanup", "time_periods", "countries", "ner", "events", "tones", "offices", "geopolitics",
        "chunks", "chunk_review", "embeddings",
    ]


@pytest.mark.parametrize("fields,expected", [
    ({"text": ""}, "todo"),
    ({"text_md": "# Tytuł", "processing_status": "NEED_MANUAL_REVIEW"}, "partial"),
    ({"text_md": "# Tytuł", "processing_status": "MD_SIMPLIFIED"}, "done"),
    ({"text": "tekst", "processing_status": "EMBEDDING_EXIST"}, "done"),
])
def test_cleanup_stage_of_a_webpage(fields, expected):
    assert _states(_session(), _doc(document_type="webpage", **fields))["cleanup"] == expected


def test_derived_stages_and_chapter_coverage_skip_advertisements():
    doc = _doc(
        text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"], tags="geopolityka,kraj-iran",
        entities_checked_at=datetime.datetime(2026, 12, 5),
    )
    states = _states(_session(positions={"DocumentTone": [1, 2], "DocumentTimePeriod": [2]}), doc)

    assert states == {
        "metadata": "todo", "chapter_list": "done", "formatting": "done", "chapter_review": "todo", "spellcheck": "todo",
        "countries": "done",
        "ner": "done", "time_periods": "partial", "events": "todo", "tones": "done",
        "offices": "todo", "geopolitics": "todo",
        "chunks": "todo", "chunk_review": "todo", "embeddings": "todo",
    }


def test_combined_checks_record_success_without_results_and_show_incomplete_sections():
    doc = _doc(document_type="webpage", text="Sam tekst.")
    checks = {"time_periods": True, "events": True, "tones": True, "geopolitics": False}
    ap.record_combined_checks(doc, 0, checks)
    ap.record_offices_check(doc, 0)
    states = _states(_session(), doc)

    assert all(states[stage] == "done" for stage in ("time_periods", "events", "tones", "offices"))
    assert states["geopolitics"] == "partial"
    assert states["embeddings"] == "todo"
    ap.record_combined_checks(doc, 0, {"geopolitics": True})
    assert _states(_session(), doc)["geopolitics"] == "done"


def test_combined_checks_cover_content_chapters_and_an_incomplete_rerun_is_visible():
    doc = _doc(text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"])
    ap.record_combined_checks(doc, 1, {"events": True, "geopolitics": True})
    ap.record_combined_checks(doc, 3, {"events": True, "geopolitics": True})
    assert _states(_session(), doc)["events"] == "partial"
    assert _states(_session(), doc)["geopolitics"] == "partial"

    ap.record_combined_checks(doc, 2, {"events": True, "geopolitics": True})
    assert _states(_session(), doc)["events"] == "done"
    assert _states(_session(), doc)["geopolitics"] == "done"
    ap.record_combined_checks(doc, 2, {"events": False})
    session = _session(positions={"DocumentEvent": [1, 2]})
    assert _states(session, doc)["events"] == "partial"


def test_offices_count_checked_chapters_without_any_office():
    doc = _doc(text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"])
    ap.record_offices_check(doc, 1)
    assert _states(_session(), doc)["offices"] == "partial"

    ap.record_offices_check(doc, 2)
    ap.set_stage_mark(doc, "chapter_review", True)
    ap.set_stage_mark(doc, "chapter_review", False)
    assert _states(_session(), doc)["offices"] == "done"


def test_geopolitics_run_that_found_nothing_is_done():
    assert _states(_session(scalar=1), _doc(text=""))["geopolitics"] == "done"


@pytest.mark.parametrize("answers,expected", [
    ([3], "done"),                  # decisions of the reviewer
    ([0, 11], "partial"),           # a model run without decisions
    ([0, None, 12], "partial"),     # only a stored dictionary rule changed the text
    ([0, None, None], "todo"),
])
def test_spellcheck_stage(answers, expected):
    session = _session()
    session.scalar.side_effect = answers

    assert ap._spellcheck_state(session, 5)[0] == expected


def test_a_run_that_found_nothing_is_partial():
    states = _states(_session(scalar=1), _doc(text=CHAPTERED))

    assert states["events"] == "partial"


@pytest.mark.parametrize("run_status,chunks,embedded,expected", [
    # fresh split: only the automatically approved noise
    ("created", [_chunk(1, status="pending"), _chunk(2, "SZUM")], [], ("done", "todo", "todo")),
    ("in_review", [_chunk(1), _chunk(3, status="pending")], [1], ("done", "partial", "done")),
    ("reviewed", [_chunk(1), _chunk(3), _chunk(2, "REKLAMA")], [1], ("done", "done", "partial")),
    ("reviewed", [_chunk(1)], [None], ("done", "done", "partial")),
])
def test_chunk_stages(run_status, chunks, embedded, expected):
    positions = {"DocumentAnalysisRun": [SimpleNamespace(id=7, status=run_status)], "DocumentEmbedding": embedded}
    states = _states(_session(positions=positions, chunks=chunks), _doc(text=""))

    assert (states["chunks"], states["chunk_review"], states["embeddings"]) == expected


def test_a_running_analysis_job_and_whole_document_embeddings():
    states = _states(_session(positions={"DocumentEmbedding": [None]}, scalar="running"), _doc(text=""))

    assert (states["chunks"], states["embeddings"]) == ("partial", "done")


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


@pytest.mark.parametrize("stage", ["metadata", "chapter_review"])
def test_put_stores_and_withdraws_the_mark(client, monkeypatch, stage):
    doc = _doc(text=CHAPTERED)
    session = _session()
    session.get.return_value = doc
    monkeypatch.setattr(crr, "get_scoped_session", lambda: session)

    url = f"/document/5/analysis_progress/{stage}"
    response = client.put(url, json={"done": True})

    assert response.status_code == 200
    assert stage in doc.analysis_progress_marks
    stages = {item["key"]: item["state"] for item in response.json["stages"]}
    assert stages[stage] == "done"
    session.commit.assert_called_once()

    response = client.put(url, json={"done": False})

    assert response.status_code == 200
    assert doc.analysis_progress_marks is None
    stages = {item["key"]: item["state"] for item in response.json["stages"]}
    assert stages[stage] == "todo"


@pytest.mark.parametrize("url,body", [
    ("/document/5/analysis_progress/nope", {"done": True}),
    ("/document/5/analysis_progress/ner", {"done": "yes"}),
])
def test_put_refuses_bad_input(client, url, body):
    assert client.put(url, json=body).status_code == 400


def _details(session, doc):
    return {stage["key"]: stage["detail"] for stage in ap.analysis_progress(session, doc)}


def test_partial_chapter_stage_names_the_missing_chapters():
    """Doc 11342: the bar said "8 z 9" and the reader had to compare two endpoints to find the one chapter."""
    doc = _doc(text=CHAPTERED + "\n\n## Czwarty\n\ntekst", chapter_types=["TEMAT", "TEMAT", "REKLAMA", "TEMAT"])

    detail = _details(_session(positions={"DocumentTone": [1]}), doc)["tones"]

    assert detail == "wyniki w 1 z 3 rozdziałów, brak: 2 (Drugi), 4 (Czwarty)"


def test_a_complete_chapter_stage_lists_nothing_missing():
    doc = _doc(text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"])

    detail = _details(_session(positions={"DocumentTone": [1, 2]}), doc)["tones"]

    assert "brak" not in detail


def test_missing_and_retry_chapters_are_disjoint_and_include_only_content():
    extra_sections = "\n\n## Szum\n\nszum\n\n## Źródła\n\nźródła\n\n## Pusty\n"
    doc = _doc(text=CHAPTERED + extra_sections,
               chapter_types=["TEMAT", "TEMAT", "REKLAMA", "SZUM", "ZRODLA", "TEMAT"])
    for position in (1, 3, 4, 5, 6):
        ap.record_combined_checks(doc, position, {"events": False, "geopolitics": False})
    ap.record_combined_checks(doc, 2, {"tones": True})
    ap.record_offices_check(doc, 1)

    stages = {s["key"]: s for s in ap.analysis_progress(_session(positions={"DocumentEvent": [1]}), doc)}
    assert stages["events"]["retry_chapters"] == [1]
    assert stages["events"]["missing_chapters"] == [2]
    assert stages["tones"]["missing_chapters"] == [1]
    assert stages["time_periods"]["missing_chapters"] == [1, 2]
    assert stages["offices"]["missing_chapters"] == [2]
    assert stages["geopolitics"]["retry_chapters"] == [1]
    assert stages["geopolitics"]["missing_chapters"] == []


def test_missing_chapters_are_shortened_on_a_long_text():
    text = "\n\n".join(f"## R{n}\n\ntekst" for n in range(1, 13))

    detail = _details(_session(positions={"DocumentTone": [1]}), _doc(text=text))["tones"]

    assert detail.endswith("i 3 kolejnych")
    assert "9 (R9)" in detail and "10 (R10)" not in detail


def test_offices_name_the_missing_chapters_too():
    doc = _doc(text=CHAPTERED, chapter_types=["TEMAT", "TEMAT", "REKLAMA"])

    detail = _details(_session(positions={"DocumentOfficeMention": [1]}), doc)["offices"]

    assert detail == "sprawdzone rozdziały: 1 z 2, brak: 2 (Drugi)"


def test_successful_single_run_settles_the_combined_retry():
    from types import SimpleNamespace

    from library.analysis_progress import clear_combined_retry

    doc = SimpleNamespace(analysis_progress_marks={"combined_checks": {"events": {"0": False, "1": False}}})

    clear_combined_retry(doc, "events", 0)
    assert doc.analysis_progress_marks["combined_checks"]["events"] == {"0": True, "1": False}

    clear_combined_retry(doc, "events")
    assert doc.analysis_progress_marks["combined_checks"]["events"] == {"0": True, "1": True}
