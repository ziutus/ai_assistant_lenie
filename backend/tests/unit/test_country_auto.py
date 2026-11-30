"""Automatic country policy, safe job integration and HTTP controls."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library import article_tagging, document_countries
from library.app_settings import country_llm_mode
from library.entity_enrichment_service import _text_digest, execute_entity_enrichment
from library.person_territory_match import find_mangled_territory_person, find_territory_person_forms


@pytest.mark.parametrize("value,expected", [(None, "none"), ("invalid", "none"), ([], "none"),
                                           ("local", "local"), ("remote", "remote"), ("none", "none")])
def test_global_default(value, expected):
    with patch("library.app_settings.get_setting", return_value=value):
        assert country_llm_mode(MagicMock()) == expected


@pytest.mark.parametrize("override,effective,used", [(None, "remote", True), ("none", "none", False),
                                                    ("local", "local", False), ("remote", "remote", True)])
def test_mode_resolution(override, effective, used):
    with patch("library.app_settings.get_setting", return_value="remote"):
        status = document_countries.country_mode_status(MagicMock(), SimpleNamespace(country_llm_mode=override))
    assert status["effective_mode"] == effective
    assert status["llm_will_be_used"] is used
    assert status["local_available"] is False


def test_no_llm_never_calls_ai_even_for_abbreviations():
    audit = {}
    with patch("library.ai.ai_ask") as ask:
        tags = article_tagging.extract_countries_hybrid("Haiti. " * 5 + "Kuba. " * 6 + "Polska DRK", "",
                                                       audit=audit, use_llm=False)
    ask.assert_not_called()
    assert tags == ["kraj-haiti"]
    assert audit["llm"]["called"] is False
    assert {d["decision"] for d in audit["decisions"]} == {"auto_threshold", "llm_skipped"}
    assert any(d["name_pl"] == "Demokratyczna Republika Konga" for d in audit["decisions"])


@pytest.mark.parametrize("mode", ["none", "local"])
def test_automatic_offline_and_glossary(mode):
    doc = SimpleNamespace(id=42, title="", tags="topic", country_llm_mode=mode)
    with patch("library.app_settings.get_setting", return_value="remote"), \
         patch("library.entity_service.apply_channel_glossary_text", return_value="Haiti. " * 5) as glossary, \
         patch("library.country_detection_audit.record_detection") as record, \
         patch("library.article_tagging._tagging_model") as remote, patch("library.ai.ai_ask") as ask:
        result = document_countries.auto_detect_document_countries(MagicMock(), doc, "original")
    remote.assert_not_called()
    ask.assert_not_called()
    assert glossary.call_args.args[2] == "original"
    assert doc.tags == "topic,kraj-haiti"
    assert result["added"] == ["haiti"]
    assert bool(result["reason"]) == (mode == "local")
    assert record.call_args.kwargs["trigger"] == "entity_enrichment"


def test_local_model_used_for_both_steps():
    doc = SimpleNamespace(id=42, title="", tags="", country_llm_mode="local")
    with patch("library.app_settings.get_setting", return_value="remote"), \
         patch("library.document_countries.local_country_model", return_value="local-model"), \
         patch("library.entity_service.apply_channel_glossary_text", return_value="Polska DRK"), \
         patch("library.country_detection_audit.record_detection"), \
         patch("library.article_tagging._tagging_model") as remote, \
         patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text='{"results": []}', usage=None)) as ask:
        document_countries.auto_detect_document_countries(MagicMock(), doc, "text")
    remote.assert_not_called()
    assert len(ask.call_args_list) == 2
    assert all(call.kwargs["model"] == "local-model" for call in ask.call_args_list)


def test_existing_country_skips_all_detection():
    doc = SimpleNamespace(tags="topic, kraj-polska")
    with patch("library.article_tagging.extract_countries_hybrid") as detect:
        assert document_countries.auto_detect_document_countries(MagicMock(), doc, "text")["added"] == []
    detect.assert_not_called()


@pytest.mark.parametrize("failure", [False, True])
def test_country_stage_precedes_threads_and_failure_is_nonfatal(monkeypatch, failure):
    doc = SimpleNamespace(id=42, title="", tags="", country_llm_mode=None,
                          text="Haiti", text_md=None, chapter_types=None)
    session = MagicMock()
    session.get.return_value = doc
    events = []
    session.commit.side_effect = lambda: events.append("commit")
    def detect(*args):
        events.append("countries")
        if failure:
            raise RuntimeError("offline")
        return {"added": ["haiti"]}
    def persons(*args, **kwargs):
        assert "countries" in events
        if not failure:
            assert "commit" in events
        return {"linked": []}
    monkeypatch.setattr(document_countries, "auto_detect_document_countries", detect)
    monkeypatch.setattr("library.db.engine.get_session", lambda: session)
    monkeypatch.setattr("library.entity_enrichment_service.heartbeat", lambda *args: None)
    monkeypatch.setattr("library.place_verification.verify_document_places", lambda *a, **k: {"tagged": []})
    monkeypatch.setattr("library.person_registry.resolve_document_persons", persons)
    monkeypatch.setattr("library.overpass_client.attach_document_pipelines", lambda *a, **k: {"resolved": []})
    job = SimpleNamespace(id="job", parameters={"document_id": 42, "text_digest": _text_digest(doc)})
    result = execute_entity_enrichment(session, job)
    assert result["country_tags"] == ([] if failure else ["haiti"])
    assert bool(result["warnings"]) == failure
    if failure:
        session.rollback.assert_called_once()


def test_nuzila_variant_and_conflicting_forms():
    person = {"id": 1, "canonical_name": "Majed Al-Nuzaili", "aliases": ["Al-Nuzaili"]}
    assert find_mangled_territory_person("Nuzila", [person]) is None
    assert find_territory_person_forms("Nuzila", ["Nuzili"], [person], mangled=True) == person
    other = {"id": 2, "canonical_name": "Turki Al-Maliki", "aliases": []}
    assert find_territory_person_forms("Nuzili", ["Almaliki"], [person, other], mangled=True) is None
    assert find_territory_person_forms("Al-Nuzaili", ["Al-Maliki"], [person, other]) is None


@pytest.fixture
def client():
    import server
    with patch.object(server, "check_auth_header"), server.app.test_client() as client:
        yield client


@pytest.mark.parametrize("path", ["/countries/llm_mode", "/document/42/countries/llm_mode"])
@pytest.mark.parametrize("body", [{}, [], {"mode": []}, {"mode": {}}, {"mode": 1}, {"mode": "invalid"}])
def test_invalid_routes(client, path, body):
    with patch("server.get_scoped_session"), patch("server.Document.get_by_id", return_value=SimpleNamespace()):
        assert client.put(path, json=body).status_code == 400


def test_routes_get_put_inherit_and_missing(client):
    session = MagicMock()
    doc = SimpleNamespace(country_llm_mode=None)
    with patch("server.get_scoped_session", return_value=session), \
         patch("server.Document.get_by_id", return_value=doc), \
         patch("library.app_settings.get_setting", return_value="remote"), \
         patch("library.app_settings.set_setting") as save:
        assert client.get("/document/42/countries/llm_mode").json["effective_mode"] == "remote"
        assert client.put("/document/42/countries/llm_mode", json={"mode": "none"}).json["effective_mode"] == "none"
        assert client.put("/document/42/countries/llm_mode", json={"mode": None}).json["effective_mode"] == "remote"
        assert client.put("/countries/llm_mode", json={"mode": None}).status_code == 200
        save.assert_called_once_with(session, "country_detection_llm_mode", None)
        assert client.get("/countries/llm_mode").json["global_mode"] == "remote"
    with patch("server.get_scoped_session"), patch("server.Document.get_by_id", return_value=None):
        assert client.get("/document/404/countries/llm_mode").status_code == 404
        assert client.put("/document/404/countries/llm_mode", json={"mode": "none"}).status_code == 404
