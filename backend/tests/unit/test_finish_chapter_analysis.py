from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
flask = pytest.importorskip("flask")

from library import chunk_review_routes as routes  # noqa: E402
from library import finish_chapter_analysis as completion  # noqa: E402
from library.analysis_progress import finish_plan  # noqa: E402
from library.db.models import Document  # noqa: E402
from library.llm_usage.context import queue_job_id  # noqa: E402

URL = "/document/42/analysis_progress/finish"
PLAN = [{"analysis": "events", "label": "Wydarzenia", "chapters": [1, 2, 3]}]


@pytest.fixture
def api(monkeypatch):
    session = MagicMock()
    session.get.return_value = Document(id=42, text="Tekst")
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(completion, "current_plan", lambda *_: PLAN)
    app = flask.Flask(__name__)
    app.register_blueprint(routes.bp)

    @app.before_request
    def auth():
        flask.g.auth = SimpleNamespace(kind=flask.request.headers.get("kind", "service"), user_id=5)

    return app.test_client(), session


def test_plan_combines_missing_and_retries_and_limits_geopolitics_to_retries():
    stages = [
        {"key": "events", "label": "Events", "missing_chapters": [3, 0], "retry_chapters": [0]},
        {"key": "geopolitics", "label": "Geo", "missing_chapters": [1], "retry_chapters": [2]},
        {"key": "pr_analysis", "label": "PR", "missing_chapters": [1]},
    ]
    assert finish_plan(stages) == [
        {"analysis": "events", "label": "Events", "chapters": [0, 3]},
        {"analysis": "geopolitics", "label": "Geo", "chapters": [2]},
    ]


def test_preview_does_not_lock_write_or_queue(api, monkeypatch):
    client, session = api
    enqueue = MagicMock()
    monkeypatch.setattr("library.job_queue.enqueue", enqueue)
    response = client.post(URL, json={"dry_run": True})
    assert response.json == {"doc_id": 42, "dry_run": True, "plan": PLAN}
    session.get.assert_called_once_with(Document, 42, with_for_update=None)
    session.commit.assert_not_called()
    enqueue.assert_not_called()
    assert client.post(URL, json={"dry_run": "true"}).status_code == 400
    assert client.post(URL, json={"dry_run": True}, headers={"kind": "read_only"}).status_code == 403


def test_start_reuses_active_job_and_checks_confirmed_plan(api, monkeypatch):
    client, session = api
    job = SimpleNamespace(id="one-job", status="queued")
    session.scalar.side_effect = [None, None, job]
    enqueue = MagicMock(return_value=job)
    monkeypatch.setattr("library.job_queue.enqueue", enqueue)
    assert client.post(URL, json={"plan": []}, headers={"kind": "user"}).status_code == 409
    for _ in range(2):
        response = client.post(URL, json={"plan": PLAN}, headers={"kind": "user"})
        assert response.status_code == 202
        assert response.json == {"job_id": "one-job", "status": "queued"}
    enqueue.assert_called_once()
    assert enqueue.call_args.kwargs["user_id"] == 5
    session.get.assert_called_with(Document, 42, with_for_update={"key_share": True})


def test_restart_skips_interrupted_call_and_continues_after_another_failure(monkeypatch):
    session = MagicMock()
    doc = Document(id=42, text="Tekst")
    session.get.return_value = doc
    session.execute.side_effect = [MagicMock(), MagicMock(), [("USD", 0.02, 0), (None, None, 1)]]
    current = {"analysis": "events", "label": "Wydarzenia", "chapter": 1}
    job = SimpleNamespace(id="job", parameters={"document_id": 42, "plan": PLAN,
                                               "input_digest": completion.input_digest(doc)},
                          initiated_by_user_id=None, progress={"current": current, "outcomes": []})
    monkeypatch.setattr(completion, "current_plan", lambda *_: PLAN)
    checkpoint = MagicMock()
    monkeypatch.setattr(completion, "heartbeat", checkpoint)
    analysed = []

    def analyse(_session, _doc, _stage, chapter, _user):
        assert queue_job_id.get() == job.id
        analysed.append(chapter)
        if chapter == 2:
            raise completion.IncompleteAnalysis("Nieczytelna odpowiedź")
        return []

    monkeypatch.setattr(completion, "_analyse", analyse)
    result = completion.execute_finish_chapter_analysis(session, job)
    assert analysed == [2, 3]
    assert [(item["chapter"], item["status"]) for item in result["outcomes"]] == [
        (1, "failed"), (2, "failed"), (3, "succeeded"),
    ]
    assert result["outcomes"][1]["error"] == "Nieczytelna odpowiedź"
    assert result["cost"] == {"amounts": [{"amount": "0.02", "currency": "USD"}], "unknown_calls": 1}
    assert checkpoint.call_args.args[-1]["current"] is None
    assert checkpoint.call_args.args[-1]["outcomes"] == result["outcomes"]
