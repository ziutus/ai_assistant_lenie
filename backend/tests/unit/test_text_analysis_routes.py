from unittest.mock import Mock

import pytest
from flask import Flask
from sqlalchemy.dialects import postgresql

from library import text_analysis_routes as routes


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


@pytest.fixture
def session(monkeypatch):
    mock = Mock()
    mock.execute.return_value.scalar_one.return_value = 0
    mock.execute.return_value.all.return_value = []
    monkeypatch.setattr(routes, "get_scoped_session", lambda: mock)
    return mock


@pytest.mark.parametrize("query", ["view=all", "analysis=x", "limit=0", "limit=101", "offset=-1", "limit=x"])
def test_bad_parameters_are_refused(client, session, query):
    assert client.get(f"/text_analyses?{query}").status_code == 400
    session.execute.assert_not_called()


@pytest.mark.parametrize("view", ["done", "missing"])
@pytest.mark.parametrize("analysis", ["any", "pr", "persuasion"])
def test_lists_are_limited_to_public_documents(client, session, view, analysis):
    body = client.get(f"/text_analyses?view={view}&analysis={analysis}").get_json()

    assert (body["view"], body["analysis"], body["total"], body["documents"]) == (view, analysis, 0, [])
    statements = [str(call.args[0].compile(dialect=postgresql.dialect())) for call in session.execute.call_args_list]
    assert all("is_private IS false" in statement for statement in statements)
    wanted = {"pr": "document_pr_analyses", "persuasion": "document_persuasion_analyses"}
    for name, table in wanted.items():
        assert (table in statements[0]) == (analysis in ("any", name))
