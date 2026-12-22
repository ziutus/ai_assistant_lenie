"""Control-question bank API tests with an in-memory database."""

from datetime import datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("flask")
pytest.importorskip("sqlalchemy")

from flask import Flask, g, request  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import scoped_session, sessionmaker  # noqa: E402

from library import control_question_routes  # noqa: E402
from library.db.models import ControlQuestion  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    engine = create_engine("sqlite://")
    ControlQuestion.__table__.create(engine)
    session = scoped_session(sessionmaker(bind=engine))
    session.add_all([
        ControlQuestion(source_file="a.md", section_header="Pytanie z importu", tags="wojsko", position=3),
        ControlQuestion(source_file="a.md", section_header="Pytanie wyłączone", tags="własny", position=4, active=False),
        ControlQuestion(source_file="b.md", section_header="Druga kategoria", position=0),
    ])
    session.commit()
    monkeypatch.setattr(control_question_routes, "get_scoped_session", lambda: session)

    app = Flask(__name__)

    @app.before_request
    def authenticate():
        kind = request.headers.get("x-api-key")
        if kind in {"user", "service"}:
            g.auth = SimpleNamespace(kind=kind)

    @app.teardown_appcontext
    def close_session(_exception):
        session.remove()

    app.register_blueprint(control_question_routes.bp)
    yield app.test_client()
    engine.dispose()


@pytest.mark.parametrize("kind", ["user", "service"])
def test_lists_all_questions_in_category_and_position_order(client, kind):
    result = client.get("/control_questions", headers={"x-api-key": kind}).get_json()

    assert result["status"] == "success"
    assert [(q["source_file"], q["position"], q["active"]) for q in result["questions"]] == [
        ("a.md", 3, True), ("a.md", 4, False), ("b.md", 0, True),
    ]
    assert [q["tags"] for q in result["questions"]] == [["wojsko"], ["własny"], []]
    assert result["tags"] == sorted(set(result["tags"]))
    assert {"wojsko", "gospodarka", "własny"} <= set(result["tags"])


def test_create_edit_move_and_deactivate(client):
    headers = {"x-api-key": "user"}
    default = client.post("/control_questions", json={"section_header": "Pytanie"}, headers=headers)
    assert default.status_code == 201
    assert default.get_json()["question"]["source_file"] == "lenie"
    assert default.get_json()["question"]["active"] is True

    created = client.post("/control_questions", json={
        "section_header": "  Jakie ma sojusze? ", "source_file": "a.md",
        "body": "Pierwszy opis", "tags": [" WOJSKO ", "WŁASNY"], "active": True,
    }, headers=headers)
    assert created.status_code == 201
    question = created.get_json()["question"]
    assert question["position"] == 5
    assert question["section_header"] == "Jakie ma sojusze?"
    assert question["tags"] == ["wojsko", "własny"]

    url = f"/control_questions/{question['id']}"
    updated = client.patch(url, json={
        "section_header": "Jakie podpisano umowy?", "body": None, "tags": [], "source_file": "b.md", "active": False,
    }, headers=headers)
    assert updated.status_code == 200
    assert updated.get_json()["question"] == {
        "id": question["id"], "source_file": "b.md", "position": 1, "section_header": "Jakie podpisano umowy?",
        "body": None, "tags": [], "active": False, "updated_at": updated.get_json()["question"]["updated_at"],
    }
    assert datetime.fromisoformat(updated.get_json()["question"]["updated_at"]) >= datetime.fromisoformat(
        question["updated_at"],
    )
    assert client.patch(url, json={"active": True}, headers=headers).get_json()["question"]["position"] == 1
    assert client.delete(url, headers=headers).status_code == 405


@pytest.mark.parametrize("fields", [
    {"section_header": None}, {"section_header": "  "}, {"section_header": "x" * 2001},
    {"body": 1}, {"tags": "wojsko"}, {"tags": ["wojsko,sojusze"]}, {"tags": [12]}, {"tags": [" "]},
    {"tags": ["x" * 250, "y" * 5]}, {"source_file": "x" * 256}, {"source_file": []},
    {"active": 1}, {"position": 20},
])
def test_bad_fields_return_a_json_error(client, fields):
    headers = {"x-api-key": "service"}
    payload = {"section_header": "Pytanie", **fields}
    for response in (
        client.post("/control_questions", json=payload, headers=headers),
        client.patch("/control_questions/1", json=fields, headers=headers),
    ):
        assert response.status_code == 400
        assert response.get_json()["message"]


def test_missing_header_wrong_payload_unknown_id_and_authentication(client):
    headers = {"x-api-key": "service"}
    assert client.post("/control_questions", json={}, headers=headers).status_code == 400
    assert client.post("/control_questions", json=[], headers=headers).status_code == 400
    assert client.patch("/control_questions/999", json={"active": False}, headers=headers).status_code == 404
    assert client.get("/control_questions").status_code == 403
    assert client.options("/control_questions").status_code == 200
