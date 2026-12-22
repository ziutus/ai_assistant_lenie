import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("flask")

import flask  # noqa: E402
from sqlalchemy import Boolean, Text, inspect  # noqa: E402

from library import chunk_review_routes  # noqa: E402
from library import control_question_selection as cqs  # noqa: E402
from library import prompt_templates as pt  # noqa: E402
from library.db.models import ControlQuestion, DocumentControlAnswer  # noqa: E402


def fake_usage(usage_log_id=1, total_tokens=5):
    """Duck-typed UsageRecord for tests that stub ai_ask() directly."""
    return SimpleNamespace(
        usage_log_id=usage_log_id,
        total_tokens=total_tokens,
        cost=SimpleNamespace(total_cost=None, currency=None, status=SimpleNamespace(value="unknown")),
    )


def _question(id_=1, header="Jaką ma armię?", tags="wojsko"):
    return SimpleNamespace(id=id_, section_header=header, tags=tags)


@pytest.fixture(autouse=True)
def prompt_session(monkeypatch):
    session = MagicMock()
    session.scalar.return_value = None
    get_session = MagicMock()
    get_session.return_value.__enter__.return_value = session
    monkeypatch.setattr(pt, "get_session", get_session)
    return session


_GOLDENS = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "control_question_prompt_goldens.json").read_text(encoding="utf-8"),
)


class TestSelectFragment:
    def test_zero_candidates_makes_no_llm_call(self, monkeypatch, prompt_session):
        called = []
        monkeypatch.setattr(cqs, "ai_ask", lambda *a, **k: called.append(1))

        selections, report = cqs.select_fragment("tekst", [], "model")

        assert selections == []
        assert report == {"invalid_json": 0, "rejected_invalid": 0, "skipped_no_candidates": 1}
        assert called == []
        prompt_session.scalar.assert_not_called()

    @pytest.mark.parametrize("golden", _GOLDENS, ids=["single_question", "multiple_questions"])
    def test_builtin_sends_original_prompt_bytes(self, monkeypatch, golden):
        ask = MagicMock(return_value=SimpleNamespace(response_text="[]", usage=None))
        monkeypatch.setattr(cqs, "ai_ask", ask)
        candidates = [_question(i + 100, header) for i, header in enumerate(golden["questions"])]

        cqs.select_fragment(golden["fragment"], candidates, "model", document_id=7)

        assert ask.call_args.args[0].encode("utf-8") == golden["prompt"].encode("utf-8")
        assert ask.call_args.kwargs == {
            "model": "model", "temperature": 0.1, "max_token_count": 3000,
            "operation": "control_question_selection", "document_id": 7,
            "prompt_version": "control_question_selection-builtin",
        }

    def test_valid_response_maps_index_to_question(self, monkeypatch):
        payload = json.dumps([{"index": 0, "answer_summary": "Ma silną armię.", "evidence": "cytat"}])
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text=payload, usage=fake_usage()),
        )

        selections, report = cqs.select_fragment("tekst", [_question()], "model")

        assert selections == [{
            "question_id": 1, "question_header": "Jaką ma armię?", "tags": "wojsko",
            "answer_summary": "Ma silną armię.", "evidence": "cytat",
            "prompt_version": "control_question_selection-builtin",
        }]
        assert report["invalid_json"] == 0
        assert report["rejected_invalid"] == 0

    def test_fenced_json_is_parsed(self, monkeypatch):
        payload = json.dumps([{"index": 0, "answer_summary": "Odpowiedź."}])
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text=f"```json\n{payload}\n```", usage=fake_usage()),
        )

        selections, _ = cqs.select_fragment("tekst", [_question()], "model")

        assert selections[0]["answer_summary"] == "Odpowiedź."
        assert selections[0]["evidence"] is None

    def test_invalid_json_reports_and_selects_nothing(self, monkeypatch):
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text="nie-json", usage=fake_usage()),
        )

        selections, report = cqs.select_fragment("tekst", [_question()], "model")

        assert selections == []
        assert report["invalid_json"] == 1

    def test_out_of_range_index_is_rejected(self, monkeypatch):
        payload = json.dumps([{"index": 5, "answer_summary": "X"}])
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text=payload, usage=fake_usage()),
        )

        selections, report = cqs.select_fragment("tekst", [_question()], "model")

        assert selections == []
        assert report["rejected_invalid"] == 1

    def test_truncated_array_recovers_complete_objects(self, monkeypatch):
        # Response cut off mid-string (response token budget exceeded) — the second
        # object never closes. Mirrors library/timeline_events.py's recovery path.
        truncated = (
            '[{"index": 0, "answer_summary": "Ma silną armię."},'
            ' {"index": 1, "answer_summary": "odpowiedź uci'
        )
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text=truncated, usage=fake_usage()),
        )

        selections, report = cqs.select_fragment(
            "tekst", [_question(0, "Q0"), _question(1, "Q1")], "model",
        )

        assert [s["question_id"] for s in selections] == [0]
        assert report["invalid_json"] == 1

    def test_missing_answer_summary_is_rejected(self, monkeypatch):
        payload = json.dumps([{"index": 0, "answer_summary": ""}])
        monkeypatch.setattr(
            cqs, "ai_ask",
            lambda *a, **k: SimpleNamespace(response_text=payload, usage=fake_usage()),
        )

        selections, report = cqs.select_fragment("tekst", [_question()], "model")

        assert selections == []
        assert report["rejected_invalid"] == 1


class TestLoadCandidateQuestions:
    def test_empty_tags_returns_nothing_without_query(self):
        session = MagicMock()

        result = cqs.load_candidate_questions(session, [])

        assert result == []
        session.scalars.assert_not_called()

    def test_filters_by_tag_overlap(self):
        rows = [_question(1, tags="wojsko,sojusze"), _question(2, tags="gospodarka")]
        session = MagicMock()
        session.scalars.return_value.all.return_value = rows

        result = cqs.load_candidate_questions(session, ["gospodarka"])

        assert result == [rows[1]]


class TestExtractDocumentControlAnswers:
    def test_no_candidates_short_circuits_without_chapters(self, monkeypatch, prompt_session):
        monkeypatch.setattr(cqs, "load_candidate_questions", lambda *a, **k: [])
        chapters_called = []
        monkeypatch.setattr(cqs, "_chapters_for_document", lambda *a, **k: chapters_called.append(1))

        result = cqs.extract_document_control_answers(
            MagicMock(), SimpleNamespace(id=1, tags=""), model="model",
        )

        assert result == {"model": "model", "answers": [], "chapters": []}
        assert chapters_called == []
        prompt_session.scalar.assert_not_called()

    def test_assigns_chapter_positions(self, monkeypatch):
        monkeypatch.setattr(cqs, "load_candidate_questions", lambda *a, **k: [_question()])
        monkeypatch.setattr(
            cqs, "_chapters_for_document",
            lambda *a, **k: [
                {"position": 1, "title": "Rozdział 1", "text": "tekst pierwszy"},
                {"position": 2, "title": "Rozdział 2", "text": "tekst drugi"},
            ],
        )
        responses = iter([
            ([{"question_id": 1, "question_header": "Q", "tags": "wojsko",
               "answer_summary": "A", "evidence": None}], {"invalid_json": 0}),
            ([], {"invalid_json": 0}),
        ])
        monkeypatch.setattr(cqs, "select_fragment", lambda *a, **k: next(responses))

        result = cqs.extract_document_control_answers(
            MagicMock(), SimpleNamespace(id=1, tags="wojsko"), model="model",
        )

        assert [(a["chapter_position"], a["answer_summary"]) for a in result["answers"]] == [(1, "A")]
        assert [report["answers"] for report in result["chapters"]] == [1, 0]


class TestRefreshDocumentControlAnswers:
    @pytest.mark.parametrize("invalid", [False, True])
    def test_resolved_version_is_used_for_usage_and_stored_answers(self, monkeypatch, prompt_session, invalid):
        task = pt.TASK_CONTROL_QUESTION_SELECTION
        edited = "{{ numbered }}\n{{ fragment }}"
        if invalid:
            edited += "{{ 1 // (fragment != 'Drugi.') }}"
        prompt_session.scalar.return_value = SimpleNamespace(
            id=3, variant=task, version=2, system_template=None, user_template=edited,
        )
        monkeypatch.setattr(cqs, "load_candidate_questions", lambda *_args: [_question()])
        monkeypatch.setattr(cqs, "_chapters_for_document", lambda *_args: [
            {"position": 1, "title": "Rozdział 1", "text": "Pierwszy."},
            {"position": 2, "title": "Rozdział 2", "text": "Drugi."},
        ])
        ask = MagicMock(return_value=SimpleNamespace(
            response_text='[{"index": 0, "answer_summary": "Odpowiedź."}]', usage=None,
        ))
        monkeypatch.setattr(cqs, "ai_ask", ask)
        session = MagicMock()

        result = cqs.refresh_document_control_answers(session, SimpleNamespace(id=1, tags="wojsko"), "model")

        expected = f"{task}-builtin" if invalid else f"{task}-v2"
        prompt_session.scalar.assert_called_once()
        assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [expected, expected]
        assert [(row.chapter_position, row.prompt_version) for row in result["rows"]] == [
            (1, expected), (2, expected),
        ]
        assert session.add_all.call_args.args[0] == result["rows"]
        if not invalid:
            assert [call.args[0] for call in ask.call_args_list] == [
                "0. Jaką ma armię?\nPierwszy.", "0. Jaką ma armię?\nDrugi.",
            ]

    def test_replace_semantics(self, monkeypatch):
        session = MagicMock()
        doc = SimpleNamespace(id=9204, tags="wojsko")
        extracted = {
            "model": "model",
            "chapters": [],
            "answers": [{
                "chapter_position": 9, "question_id": 1, "question_header": "Q",
                "tags": "wojsko", "answer_summary": "A", "evidence": None,
            }],
        }
        monkeypatch.setattr(cqs, "extract_document_control_answers", lambda *a, **k: extracted)

        result = cqs.refresh_document_control_answers(session, doc)

        session.execute.assert_called_once()
        delete_sql = str(session.execute.call_args.args[0])
        assert "DELETE FROM document_control_answers" in delete_sql
        session.add_all.assert_called_once()
        row = session.add_all.call_args.args[0][0]
        assert row.document_id == 9204
        assert row.chapter_position == 9
        assert row.answer_summary == "A"
        assert row.prompt_version is None
        assert result["rows"] == [row]


def test_control_question_orm_model():
    mapper = inspect(ControlQuestion)
    columns = mapper.mapper.columns

    assert ControlQuestion.__tablename__ == "control_questions"
    assert set(columns.keys()) == {
        "id", "source_file", "section_header", "body", "tags", "position", "active",
        "created_at", "updated_at",
    }
    assert isinstance(columns["active"].type, Boolean)
    assert isinstance(columns["section_header"].type, Text)


def test_document_control_answer_orm_model():
    mapper = inspect(DocumentControlAnswer)
    columns = mapper.mapper.columns

    assert DocumentControlAnswer.__tablename__ == "document_control_answers"
    assert set(columns.keys()) == {
        "id", "document_id", "chapter_position", "question_id", "question_header",
        "tags", "answer_summary", "evidence", "created_at", "prompt_version",
    }
    assert list(columns["document_id"].foreign_keys)[0].target_fullname == "documents.id"
    assert list(columns["question_id"].foreign_keys)[0].target_fullname == "control_questions.id"
    assert columns["prompt_version"].nullable
    assert "idx_document_control_answers_document_chapter" in {
        index.name for index in DocumentControlAnswer.__table__.indexes
    }


@pytest.mark.parametrize("prompt_version", [None, "control_question_selection-v2"])
def test_document_control_questions_endpoint(monkeypatch, prompt_version):
    row = DocumentControlAnswer(
        document_id=7, chapter_position=2, question_id=3, question_header="Jaką ma armię?",
        tags="wojsko", answer_summary="Ma silną armię.", evidence="cytat",
        prompt_version=prompt_version,
    )
    query = MagicMock()
    query.filter.return_value.order_by.return_value.all.return_value = [row]
    session = MagicMock()
    session.get.return_value = SimpleNamespace(id=7)
    session.query.return_value = query
    monkeypatch.setattr(chunk_review_routes, "get_scoped_session", lambda: session)
    app = flask.Flask(__name__)
    app.register_blueprint(chunk_review_routes.bp)

    response = app.test_client().get("/document/7/control_questions")

    assert response.status_code == 200
    assert response.get_json()["control_questions"] == [{
        "chapter_position": 2, "question_id": 3, "question_header": "Jaką ma armię?",
        "tags": "wojsko", "answer_summary": "Ma silną armię.", "evidence": "cytat",
        "prompt_version": prompt_version,
    }]
