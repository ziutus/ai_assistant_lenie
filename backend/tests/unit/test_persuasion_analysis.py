import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from library import llm_model_registry as registry
from library import persuasion_analysis as pa
from library import persuasion_routes as routes
from library import prompt_templates as pt
from library.db.models import Document, DocumentPersuasionAnalysis, DocumentPersuasionSignal

URL = "/document/5/persuasion_analysis"
MODEL = routes.DEFAULT_MODEL
QUOTE = "Od dawna przecież wiemy, że sojusznik nie da gwarancji."
REASON = "Nie da, bo w traktacie nie ma takiego zapisu."
TEXT = f"{QUOTE} [link2] {REASON}"


def finding(**changes):
    return {"code": "bandwagon", "who": "autor tekstu", "thesis": "Gwarancji nie będzie.", "quote": QUOTE,
            "signal_phrase": "Od dawna przecież wiemy", "support": "argument_in_text", "support_quote": REASON,
            "explanation": "Powołanie na wiedzę wszystkich.", **changes}


def test_ground_keeps_quoted_findings_and_their_support():
    kept, rejected = pa.ground([finding(), finding()], TEXT)

    assert rejected == 0
    assert len(kept) == 1
    assert kept[0]["signal_phrase"] == "Od dawna przecież wiemy"
    assert (kept[0]["support"], kept[0]["support_quote"]) == ("argument_in_text", REASON)


@pytest.mark.parametrize("changes", [{"quote": "Zdanie, którego w tekście nie ma."}, {"code": "other"},
                                     {"who": None}, {"support": "maybe"}])
def test_ground_rejects_unusable_findings(changes):
    assert pa.ground([finding(**changes)], TEXT) == ([], 1)


def test_ground_clears_what_cannot_be_checked():
    kept, _ = pa.ground([finding(signal_phrase="nikt nie ma wątpliwości", support_quote="Wymyślony argument z głowy.")],
                        TEXT)

    assert kept[0]["signal_phrase"] is None
    assert (kept[0]["support"], kept[0]["support_quote"]) == ("unverified", None)


def test_long_text_is_read_in_fragments_without_cutting():
    text = "\n\n".join(f"Akapit numer {i}. " + "słowo " * 500 for i in range(30))

    prompts = pa.render_prompts("{{ text }}", title="t", text=text)

    assert len(prompts) > 1
    assert all(f"Akapit numer {i}." in "".join(prompts) for i in range(30))
    assert pa.input_size("x", title="t", text=text)["fragments"] == len(prompts)


def test_builtin_prompt_is_valid_and_keeps_its_contract():
    builtin = pt.builtin(pt.TASK_PERSUASION, pt.TASK_PERSUASION)
    pt.validate(pt.TASK_PERSUASION, pt.TASK_PERSUASION, None, builtin.user)
    pt.validate(pt.TASK_PERSUASION, pt.TASK_PERSUASION, None, "Własne zasady.")
    prompt = pa.render_prompts("Własne zasady.", title="Tytuł", text=TEXT)[0]

    assert "signal_phrase" in prompt and "converted_skeptic" in prompt and "Tytuł" in prompt
    assert "[link2]" not in prompt
    with pytest.raises(pt.TemplateInvalid):
        pt.validate(pt.TASK_PERSUASION, pt.TASK_PERSUASION, None,
                    builtin.user.replace('{"findings":', '{"other":'))


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


@pytest.fixture
def setup(monkeypatch):
    doc = Document(id=5, document_type="webpage", is_private=False, text_md=TEXT, title="Tytuł")
    session = Mock()
    session.get.side_effect = lambda cls, key, **kw: doc if cls is Document and key == doc.id else None
    session.scalar.return_value = None
    session.scalars.return_value.all.return_value = []
    written = []

    def add(row):
        row.id = 100 + len(written)
        if isinstance(row, DocumentPersuasionSignal):
            row.status = row.status or "proposed"
        written.append(row)

    session.add.side_effect = add
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    monkeypatch.setattr(registry, "is_selectable", lambda model, task: model == MODEL and task == routes.TASK)
    model = Mock(return_value=SimpleNamespace(response_text=json.dumps({"findings": [finding()]}),
                                              usage=SimpleNamespace(usage_log_id=7)))
    monkeypatch.setattr(routes.ai, "ai_ask", model)
    return doc, session, model, written


def test_run_stores_findings_with_prompt_version(client, setup):
    _, session, model, written = setup

    response = client.post(URL, json={"model": MODEL})

    assert response.status_code == 200
    analysis, signal = written
    assert isinstance(analysis, DocumentPersuasionAnalysis)
    assert (analysis.prompt_version, analysis.usage_log_ids) == ("persuasion_analysis-builtin", [7])
    assert signal.signal_phrase == "Od dawna przecież wiemy"
    assert signal.details["support"] == "argument_in_text"
    session.commit.assert_called_once()


@pytest.mark.parametrize("path", ["", "/prompt", "/import"])
def test_private_documents_are_refused(client, setup, path):
    doc, session, model, written = setup
    doc.is_private = True

    response = client.get(URL + path) if path == "/prompt" else client.post(URL + path, json={})

    assert response.status_code == 409
    model.assert_not_called()
    assert written == []


def test_agent_gets_the_active_prompt_and_saves_findings_without_a_paid_call(client, setup):
    _, _, model, written = setup
    prompt = client.get(URL + "/prompt").get_json()
    body = {"model": "claude-code/test", "prompt_version": prompt["prompt_version"],
            "text_sha256": prompt["text_sha256"], "findings": [finding()]}

    response = client.post(URL + "/import", json=body)

    assert response.status_code == 200
    assert response.get_json()["latest_analysis"]["cost"] is None
    assert (written[0].model, written[0].usage_log_ids) == ("claude-code/test", [])
    model.assert_not_called()


@pytest.mark.parametrize("changes,status", [({"model": "openrouter/x"}, 400), ({"prompt_version": "inny"}, 400),
                                            ({"text_sha256": "0"}, 409), ({"findings": "x"}, 400)])
def test_import_checks_its_input(client, setup, changes, status):
    prompt = client.get(URL + "/prompt").get_json()
    body = {"model": "claude-code/test", "prompt_version": prompt["prompt_version"],
            "text_sha256": prompt["text_sha256"], "findings": [], **changes}

    assert client.post(URL + "/import", json=body).status_code == status
    assert setup[3] == []



def test_borderline_findings_are_kept_apart_and_a_sure_twin_wins():
    unsure = finding(borderline=True, doubt=" Nie wiadomo, jaką tezę podważa. ")
    other = finding(code="fear", borderline=True, doubt="Groźba ma też uzasadnienie.")

    kept, rejected = pa.ground([unsure, other, finding()], TEXT)

    assert rejected == 0
    assert [(item["code"], item["borderline"], item["doubt"]) for item in kept] == [
        ("bandwagon", False, None), ("fear", True, "Groźba ma też uzasadnienie.")]


def test_borderline_findings_have_their_own_answer_limit():
    sure, unsure = [finding()] * 12, [finding(borderline=True)] * 7

    limited = pa.limit_fragment(unsure + sure)

    assert (len(limited), sum(item.get("borderline", False) for item in limited)) == (15, 5)


def test_import_stores_a_borderline_finding_with_its_doubt(client, setup):
    _, _, _, written = setup
    prompt = client.get(URL + "/prompt").get_json()
    body = {"model": "claude-code/test", "prompt_version": prompt["prompt_version"],
            "text_sha256": prompt["text_sha256"], "findings": [finding(borderline=True, doubt="Za i przeciw.")]}

    assert client.post(URL + "/import", json=body).status_code == 200
    assert (written[1].status, written[1].details["doubt"]) == ("borderline", "Za i przeciw.")
