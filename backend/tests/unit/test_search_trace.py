"""Search traces: recording, limits, privacy redaction and the HTTP contract."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flask
import pytest

from library import search_routes as routes
from library.search import trace as search_trace
from library.search.types import InterpretationStatus, ParsedSearchQuery, SearchFilters
from library.search_service import SearchService


class _Session:
    """Just enough of a session for trace.py: rows by id and the list of public document ids."""

    def __init__(self, rows=None, public_ids=(), fail=False):
        self.rows = rows or {}
        self.public_ids = list(public_ids)
        self.fail = fail
        self.added = None
        self.committed = self.rolled_back = self.closed = False

    def __call__(self):
        return self

    def execute(self, statement):
        if self.fail:
            raise RuntimeError("db down")
        return SimpleNamespace(rowcount=0)

    def add(self, row):
        self.added = row

    def flush(self):
        self.added.id = 123

    def get(self, model, key, **kwargs):
        return self.rows.get(key) if model is search_trace.SearchTrace else None

    def scalars(self, statement):
        return list(self.public_ids)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def _row(trace_id, trace):
    return SimpleNamespace(id=trace_id, trace=trace, comment=None, interpretation_log_id=None,
                           created_at=None, expires_at=None)


def _candidate(document_id):
    return {"document_id": document_id, "title": f"Tytuł {document_id}", "snippet": f"Treść {document_id}"}


def test_save_returns_id_and_a_failed_write_returns_none():
    session = _Session()
    assert search_trace.save_trace({"returned": [1]}, session_factory=session) == 123
    assert session.committed and session.closed and session.added.trace["schema"] == 1

    broken = _Session(fail=True)
    assert search_trace.save_trace({}, session_factory=broken) is None
    assert broken.rolled_back and broken.closed


def test_size_limit_drops_fragments_before_candidates(monkeypatch):
    trace = {name: [_candidate(i) for i in range(100)] for name in ("lexical", "semantic", "ranking")}
    trace["interpretation"] = {"raw_response": "x" * 50_000}
    monkeypatch.setattr(search_trace, "MAX_TRACE_BYTES", 12_000)
    result = search_trace.limit_size(trace)
    assert result["truncated"]
    assert len(result["lexical"]) <= search_trace.MAX_CANDIDATES
    assert all("snippet" not in item for item in result["ranking"])
    assert len(result["interpretation"]["raw_response"]) == search_trace.MAX_RAW_RESPONSE
    assert search_trace._size(result) <= 12_000


def test_private_and_deleted_documents_leave_only_ids_and_scores():
    stored = {
        "request": {"mode": "explicit", "origin_trace_id": 1},
        "ranking": [_candidate(10), _candidate(90)],
        "lexical": [_candidate(91)],
        "answers": [{"requested_document_ids": [10, 90], "paragraphs": [{"text": "poufne"}],
                     "sources": [{"id": 90, "title": "Prywatna"}]}],
    }
    origin = {"request": {"mode": "natural", "natural_query": "pytanie"}, "semantic": [_candidate(90)]}
    session = _Session(rows={2: _row(2, stored), 1: _row(1, origin)}, public_ids=[10])

    result = search_trace.get_trace(2, session_factory=session)

    assert result["ranking"][0]["title"] == "Tytuł 10"
    assert result["ranking"][1] == {"document_id": 90, "redacted": True}
    assert result["lexical"] == [{"document_id": 91, "redacted": True}]
    assert result["answers"][0]["sources"] == [{"id": 90}]
    assert "paragraphs" not in result["answers"][0]
    assert result["origin"]["request"]["natural_query"] == "pytanie"
    assert "title" not in result["origin"]["semantic"][0]
    assert stored["ranking"][1]["title"] == "Tytuł 90"  # redaction does not rewrite the row
    assert search_trace.get_trace(999, session_factory=session) is None


def test_only_latest_answers_are_kept():
    row = _row(5, {"answers": [{"n": n} for n in range(3)]})
    search_trace.append_answer(5, {"n": 3}, session_factory=_Session(rows={5: row}))
    assert [a["n"] for a in row.trace["answers"]] == [1, 2, 3]


def test_search_service_records_candidates_ranking_and_timings():
    lexical = [{"document_id": 1, "title": "Artykuł", "text_for_scoring": "handel handel", "similarity": 0.0,
                "id": None}]
    semantic = [
        {"document_id": 2, "id": 77, "chunk_id": 5, "title": "Inny", "text": "fragment", "similarity": 0.95},
        {"document_id": 3, "id": 78, "chunk_id": None, "title": "Trzeci", "text": "fragment", "similarity": 0.4},
    ]
    service = SearchService(MagicMock())
    service.repo = MagicMock()
    service.repo.search_text.return_value = lexical
    service.repo.get_similar.return_value = semantic
    trace = {}
    with patch.object(service, "_get_model", return_value="model-x"), \
            patch("library.embedding.get_embedding",
                  return_value=SimpleNamespace(status="success", embedding=[0.1])):
        results = service.search("handel", SearchFilters(languages=("pl",)), limit=2, trace=trace)

    assert [r["document_id"] for r in results] == [2, 1]
    assert [r["document_id"] for r in trace["ranking"]] == [2, 1, 3]  # also what did not fit
    assert trace["ranking"][0]["reason"] == "semantic_similarity"
    assert trace["ranking"][1]["reason"] == "text_score" and trace["ranking"][1]["coverage"] == 1.0
    assert trace["semantic"][0]["embedding_id"] == 77
    assert trace["execution"]["embedding_model"] == "model-x"
    assert trace["execution"]["include_recipes"] is False
    assert trace["execution"]["filters"] == {"languages": ["pl"]}
    assert set(trace["timings_ms"]) == {"lexical", "embedding", "semantic", "merge"}


@pytest.fixture
def client():
    app = flask.Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


def _service(results):
    service = MagicMock()
    service.search.return_value = results
    return service


@pytest.fixture
def saved(monkeypatch):
    calls = []

    def fake(trace, **kwargs):
        calls.append((trace, kwargs))
        return 123

    monkeypatch.setattr(routes, "save_trace", fake)
    monkeypatch.setattr(routes, "get_scoped_session", lambda: MagicMock())
    return calls


def test_explicit_search_gets_a_trace_id(client, saved, monkeypatch):
    monkeypatch.setattr(routes, "SearchService", lambda session: _service([{"document_id": 4}]))
    response = client.post("/search", json={"query": "wojna", "origin_trace_id": 9})
    assert response.get_json()["trace_id"] == 123
    trace, kwargs = saved[0]
    assert trace["request"]["mode"] == "explicit" and trace["request"]["origin_trace_id"] == 9
    assert trace["returned"] == [4] and trace["interpretation"] is None
    assert kwargs["interpretation_log_id"] is None


def test_natural_search_records_the_interpretation(client, saved, monkeypatch):
    parsed = ParsedSearchQuery(query="konflikt", interpretation_summary="x")
    monkeypatch.setattr(routes, "parse_search_query", lambda query: SimpleNamespace(
        parsed_query=parsed, interpretation_log_id=55, status=InterpretationStatus.PARSED, fallback_used=False,
        model="Bielik", prompt_version="search_query_parse-builtin", raw_response='{"query":"konflikt"}',
        error_code=None, error_message=None, llm_latency_ms=10,
    ))
    monkeypatch.setattr(routes, "SearchService", lambda session: _service([]))
    body = client.post("/search", json={"natural_query": "co z wojną w 2022?"}).get_json()
    assert body["trace_summary"]["natural_query"] == "co z wojną w 2022?"
    trace, kwargs = saved[0]
    assert kwargs["interpretation_log_id"] == 55
    assert trace["interpretation"]["prompt_version"] == "search_query_parse-builtin"
    assert trace["interpretation"]["raw_response"] == '{"query":"konflikt"}'


def test_failed_trace_write_does_not_break_search(client, monkeypatch):
    monkeypatch.setattr(routes, "get_scoped_session", lambda: MagicMock())
    monkeypatch.setattr(routes, "save_trace", MagicMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(routes, "SearchService", lambda session: _service([]))
    response = client.post("/search", json={"query": "x"})
    assert response.status_code == 200 and response.get_json()["trace_id"] is None


def test_failed_search_is_still_traced(client, saved, monkeypatch):
    service = MagicMock()
    service.search.side_effect = RuntimeError("embedding")
    monkeypatch.setattr(routes, "SearchService", lambda session: service)
    response = client.post("/search", json={"query": "x"})
    assert response.status_code == 503 and response.get_json()["trace_id"] == 123
    assert saved[0][0]["execution"]["error"] == "RuntimeError"


@pytest.mark.parametrize("value", [0, "3", True])
def test_bad_origin_is_400(client, value):
    assert client.post("/search", json={"query": "x", "origin_trace_id": value}).status_code == 400


def test_trace_read_and_comment(client, monkeypatch):
    monkeypatch.setattr(routes, "get_trace", lambda trace_id: {"trace_id": trace_id} if trace_id == 1 else None)
    assert client.get("/search/traces/1").get_json() == {"trace_id": 1}
    assert client.get("/search/traces/2").status_code == 404
    comment = MagicMock(return_value=True)
    monkeypatch.setattr(routes, "set_comment", comment)
    assert client.put("/search/traces/1/comment", json={"comment": "miało być o X"}).status_code == 200
    comment.assert_called_once_with(1, "miało być o X")
    assert client.put("/search/traces/1/comment", json={"comment": "a" * 2001}).status_code == 400


@pytest.mark.parametrize("failure", [None, routes.search_answer.InvalidAnswer])
def test_answer_is_attached_to_its_trace(client, monkeypatch, failure):
    appended = MagicMock()
    monkeypatch.setattr(routes, "append_answer", appended)
    monkeypatch.setattr(routes, "get_scoped_session", lambda: MagicMock())

    def answer(*args):
        if failure:
            raise failure
        return {"model": "m", "prompt_version": "search_answer-v2", "paragraphs": [], "sources": [],
                "skipped_source_ids": []}

    monkeypatch.setattr(routes.search_answer, "answer", answer)
    response = client.post("/search/answer", json={
        "question": "Co?", "document_ids": [1], "model": "m", "trace_id": 7})
    assert response.status_code == (502 if failure else 200)
    trace_id, recorded = appended.call_args.args
    assert trace_id == 7 and recorded["requested_document_ids"] == [1]
    assert recorded["error"] == ("invalid_answer" if failure else None)
    assert recorded.get("prompt_version") == (None if failure else "search_answer-v2")
