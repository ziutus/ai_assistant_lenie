"""Model choice and one-chapter tone / period endpoints (chunk_review_routes.py, library/chapter_analysis_model.py)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

pytest.importorskip("sqlalchemy")
flask = pytest.importorskip("flask")

from library import app_settings  # noqa: E402
from library import chapter_analysis_model as cam  # noqa: E402
from library import chunk_review_routes as crr  # noqa: E402
from library import llm_model_registry, time_periods, tones  # noqa: E402
from library.db.models import (  # noqa: E402
    CountryRelationAssessment, Document, DocumentEvent, DocumentInformationSource, DocumentTimePeriod, DocumentTone,
    GeoEvent, InformationSource,
)


@pytest.fixture
def client():
    app = flask.Flask(__name__)
    app.register_blueprint(crr.bp)
    return app.test_client()


CHAPTERED = "## Pierwszy\n\ntekst pierwszego rozdziału\n\n## Drugi\n\ntekst drugiego rozdziału\n\n## Trzeci\n\ntekst"


@pytest.fixture
def session(monkeypatch):
    sess = MagicMock()
    sess.get.side_effect = lambda model, pk: Document(id=5, text_md=CHAPTERED) if model is Document else None
    monkeypatch.setattr(crr, "get_scoped_session", lambda: sess)
    return sess


def _allow(monkeypatch, *allowed):
    monkeypatch.setattr(llm_model_registry, "is_selectable", lambda model, task="x": model in allowed)
    monkeypatch.setattr(
        llm_model_registry, "selectable_models",
        lambda task="x": [{"id": m, "available": True} for m in allowed],
    )


# --- the household default ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("valid_events", [True, False])
def test_combined_chapter_sends_one_prompt_and_stores_only_usable_sections(
    client, session, monkeypatch, valid_events,
):
    from library import combined_chapter_analysis as combined

    event_quote = "W 2020 roku Polska wysłała pomoc do Czech."
    source_quote = "Ukazała się książka."
    doc = Document(id=5, text=f"{event_quote} {source_quote}")
    session.get.side_effect = None
    session.get.return_value = doc
    monkeypatch.setattr(cam, "default_model", lambda *_: "bielik")
    monkeypatch.setattr(llm_model_registry, "model_details", lambda *_: {"supports_structured_outputs": True})
    monkeypatch.setattr(combined.geo, "analysis_input", lambda *_: (doc.text, ["polska", "czechy"]))
    pt = combined.prompt_templates
    task = pt.TASK_COMBINED_CHAPTER_ANALYSIS
    label = f"{task}-v4"
    templates = {
        (task, task): pt.ResolvedTemplate(4, label, None, "Wersja 4: {{ geopolitics }}\n{{ fragment }}"),
        (pt.TASK_GEOPOLITICS, combined.geo.VARIANT): pt.ResolvedTemplate(
            3, "event_extraction-v3", "Kraje: {{ countries }}", "Geopolityka: {{ fragment }}",
        ),
    }
    load = MagicMock(side_effect=lambda *key: templates[key])
    monkeypatch.setattr(pt, "load_active_prompt", load)
    session.scalar.side_effect = [InformationSource(id=2, canonical_name="Książka"), None]
    raw_event = {"date_text": "2020", "description": "Polska wysłała pomoc", "quote": event_quote}
    publication = {"type": "source", "description": "Książka", "quote": source_quote}
    payload = {
        "tone": {"emocja": "neutralny", "nacechowanie": "neutralne", "intensywnosc": "niska"},
        "periods": [{"subject_period_label": "współczesność", "subject_period_start_year": 2020}],
        "events": [raw_event, publication] if valid_events else [{"quote": "cytat spoza dokumentu"}],
        "geopolitics": [{
            "title": "Pomoc", "date": "2020", "date_text": "w 2020 roku", "quote": event_quote,
            "participants": [{"country": "polska", "role": "actor"}, {"country": "czechy", "role": "target"}],
            "relation": {"from": "polska", "to": "czechy", "axis": "political", "score": 1},
        }],
    }
    ask = MagicMock(return_value=SimpleNamespace(response_text=json.dumps(payload)))
    monkeypatch.setattr(combined, "ai_ask", ask)
    create_event = MagicMock(return_value=(SimpleNamespace(id=1, event_date=None), True))
    propose = MagicMock(return_value=(SimpleNamespace(id=1), True))
    monkeypatch.setattr(combined.geo, "create_event", create_event)
    monkeypatch.setattr(combined.geo, "propose_assessment", propose)
    monkeypatch.setattr(combined.office_mentions_service, "detect", lambda *a, **k: [])

    response = client.post("/document/5/chapter/0/analyse_all")

    assert response.status_code == 200
    assert response.json["llm_calls"] == 1
    assert response.json["incomplete"] == ([] if valid_events else ["events"])
    assert response.json["events_found"] == int(valid_events)
    if valid_events:
        assert response.json["issues"] == []
    else:
        assert response.json["issues"][0]["section"] == "events"
        assert response.json["issues"][0]["rejected"][0]["why"] == "cytatu nie ma w tekście lub brak opisu"
    ask.assert_called_once()
    assert ask.call_args.args[0] == (
        "Wersja 4: Kraje: polska, czechy\n\n"
        f"Geopolityka: (wspólny fragment zamieszczony na końcu)\n{doc.text}"
    )
    assert [call.args for call in load.call_args_list] == list(templates)
    assert ask.call_args.kwargs["prompt_version"] == label
    assert ask.call_args.kwargs["model"] == "bielik"
    schema = ask.call_args.kwargs["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == {"tone", "periods", "events", "geopolitics"}
    assert doc.analysis_progress_marks["combined_checks"]["events"] == {"0": valid_events}
    stored = [row for call in session.add_all.call_args_list for row in call.args[0]]
    stored.extend(call.args[0] for call in session.add.call_args_list)
    assert {type(row): row.prompt_version for row in stored} == {
        DocumentTone: label, DocumentTimePeriod: label,
        **({DocumentEvent: label, DocumentInformationSource: label} if valid_events else {}),
    }
    assert response.json["geopolitics_proposed"] == 1
    for call, model in ((create_event, GeoEvent), (propose, CountryRelationAssessment)):
        assert call.call_args.kwargs["prompt_version"] == "combined-v2/v4/v3"
        longest = combined._geopolitics_version(f"{task}-v2147483647", "event_extraction-v2147483647")
        assert len(longest) <= model.__table__.c.prompt_version.type.length
    session.commit.assert_called_once()


@pytest.mark.parametrize("tone_model", ["bielik", "tone-model"])
@pytest.mark.parametrize("second_has_events", [True, False])
def test_rejected_events_of_one_fragment_keep_those_of_the_others(monkeypatch, second_has_events, tone_model):
    """Doc 11342: one fragment with only relative dates used to discard the whole chapter's events."""
    from library import combined_chapter_analysis as combined
    from library import timeline_events

    first, second = "Ostatnio Polska wysłała pomoc.", "W 2020 roku Czechy odpowiedziały."
    doc = Document(id=5, text=first)
    monkeypatch.setattr(combined, "chapter_fragments", lambda *_: ([first, second], 0))
    monkeypatch.setattr(combined.geo, "analysis_input", lambda *_: (doc.text, []))
    pt = combined.prompt_templates
    task = pt.TASK_COMBINED_CHAPTER_ANALYSIS
    # Only the second fragment invalidates the edited template. Every request must then use the built-in.
    template = pt.ResolvedTemplate(3, f"{task}-v3", None, "{{ 1 // (fragment != " + repr(second) + ") }}")
    load = MagicMock(return_value=template)
    monkeypatch.setattr(pt, "load_active_prompt", load)
    monkeypatch.setattr(timeline_events, "load_temporal_candidates", lambda *_: [])
    answers = [
        {"events": [{"date_text": "ostatnio", "description": "pomoc", "quote": first}]},
        {"events": [{"date_text": "2020", "description": "odpowiedź", "quote": second}] if second_has_events else []},
    ]
    ask = MagicMock(side_effect=[
        SimpleNamespace(response_text=json.dumps(answer)) for answer in answers
    ])
    monkeypatch.setattr(combined, "ai_ask", ask)
    stored = []
    monkeypatch.setattr(
        timeline_events, "store_document_events", lambda s, d, timeline, **k: stored.extend(timeline["events"]),
    )
    monkeypatch.setattr(combined.office_mentions_service, "detect", lambda *a, **k: [])
    monkeypatch.setattr(combined, "record_offices_check", lambda *_: None)

    monkeypatch.setattr(cam, "default_model", lambda *_: tone_model)
    separate_tone = MagicMock(return_value={})
    monkeypatch.setattr(tones, "refresh_document_tones", separate_tone)

    result = combined.analyse_chapter(MagicMock(), doc, 0, "bielik")

    # A tone model of its own is asked separately; the common answer's tone is then ignored.
    assert separate_tone.called is (tone_model != "bielik")
    assert ("tone" in result["incomplete"]) is (tone_model == "bielik")

    assert ("events" in result["incomplete"]) is not second_has_events
    assert len(stored) == int(second_has_events)
    load.assert_called_once_with(task, task)
    assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [f"{task}-builtin"] * 2
    assert all(row["prompt_version"] == f"{task}-builtin" for row in stored)
    rejected = [item for item in result["issues"] if item["section"] == "events"]
    assert [item["rejected"][0]["date_text"] for item in rejected] == ([] if second_has_events else ["ostatnio"])
    warning = "Rozdział 0. Odrzucone wydarzenia: 1 (nierozpoznana data: „ostatnio”)."
    assert result["warnings"] == ([warning] if second_has_events else [])


def test_default_is_the_saved_choice_while_allowed(monkeypatch):
    _allow(monkeypatch, "saved-model", cam.DEFAULT_MODEL)
    monkeypatch.setattr(app_settings, "get_setting", lambda session, key: "saved-model")

    assert cam.default_model(MagicMock()) == "saved-model"


def test_default_falls_back_to_bielik_when_the_saved_model_is_gone(monkeypatch):
    _allow(monkeypatch, cam.DEFAULT_MODEL)
    monkeypatch.setattr(app_settings, "get_setting", lambda session, key: "retired-model")

    assert cam.default_model(MagicMock()) == cam.DEFAULT_MODEL


def test_default_falls_back_to_the_first_available_model(monkeypatch):
    _allow(monkeypatch, "other")
    monkeypatch.setattr(app_settings, "get_setting", lambda session, key: None)

    assert cam.default_model(MagicMock()) == "other"


def test_the_task_is_in_the_model_allowlist():
    assert cam.TASK in llm_model_registry._TASKS


def test_get_model_lists_models_and_the_default(client, session, monkeypatch):
    _allow(monkeypatch, "a", cam.DEFAULT_MODEL)
    monkeypatch.setattr(app_settings, "get_setting", lambda s, key: None)

    body = client.get("/chapter_analysis/model").get_json()

    assert body["default_model"] == cam.DEFAULT_MODEL
    assert body["saved"] is False
    assert {m["id"] for m in body["models"]} == {"a", cam.DEFAULT_MODEL}


def test_put_model_stores_it_and_rejects_an_unknown_one(client, session, monkeypatch):
    _allow(monkeypatch, "a", cam.DEFAULT_MODEL)
    stored = {}
    monkeypatch.setattr(app_settings, "set_setting", lambda s, key, value: stored.update({key: value}))
    monkeypatch.setattr(app_settings, "get_setting", lambda s, key: stored.get(key))

    ok = client.put("/chapter_analysis/model", json={"model": "a"})
    bad = client.put("/chapter_analysis/model", json={"model": "nope"})
    missing = client.put("/chapter_analysis/model", json={})
    cleared = client.put("/chapter_analysis/model", json={"model": None})

    assert ok.status_code == 200 and ok.get_json()["default_model"] == "a" and ok.get_json()["saved"] is True
    assert stored[cam.SETTING_KEY] is None  # the last call cleared it
    assert bad.status_code == 400
    assert missing.status_code == 400
    assert cleared.get_json()["saved"] is False


# --- one chapter -------------------------------------------------------------------------------------------------

TEXT_MD_WITH_HEADING = "Wstęp.\n\n## Rozdział\n\nTreść."


def test_detect_tone_runs_one_chapter_with_the_chosen_model(client, session, monkeypatch):
    _allow(monkeypatch, "picked", cam.DEFAULT_MODEL)
    seen = {}

    def fake_refresh(sess, doc, model=None, *, chapter_position=None, keep_previous_on_failure=False,
                     editor_numbering=False):
        seen.update(model=model, chapter_position=chapter_position, keep=keep_previous_on_failure)
        return {
            "model": model, "rows": [object()],
            "tones": [{"chapter_position": 3, "emotion": "smutny", "sentiment": "negatywne", "intensity": "wysoka",
                       "secondary_emotions": None, "registers": None, "evidence": "e"}],
            "chapters": [{"chapter_position": 3, "chapter_title": "T", "tones": 1, "fragments": 2,
                          "fragments_skipped": 0, "usage_log_ids": [1], "llm_cost_amount": "0.1"}],
        }

    monkeypatch.setattr(tones, "refresh_document_tones", fake_refresh)

    r = client.post("/document/5/chapter/3/detect_tone", json={"model": "picked"})

    body = r.get_json()
    assert r.status_code == 200
    assert seen == {"model": "picked", "chapter_position": 3, "keep": True}
    assert body["tones"][0]["emotion"] == "smutny"
    assert body["kept_previous"] is False
    assert body["report"]["fragments"] == 2
    assert "usage_log_ids" not in body["report"] and "chapter_title" not in body["report"]
    session.commit.assert_called_once()


@pytest.mark.parametrize(("path", "module", "func"), [
    ("detect_tone", tones, "refresh_document_tones"),
    ("detect_time_period", time_periods, "refresh_document_periods"),
])
def test_an_article_without_headings_is_analysed_as_one_whole_document_row(
    client, monkeypatch, path, module, func,
):
    """The reader shows such an article as chapter 1, but its rows are stored with chapter_position NULL."""
    sess = MagicMock()
    sess.get.side_effect = lambda model, pk: Document(id=5, text_md="Zwykły artykuł bez nagłówków.")
    monkeypatch.setattr(crr, "get_scoped_session", lambda: sess)
    monkeypatch.setattr(cam, "default_model", lambda s, *_: "m")
    seen = {}
    monkeypatch.setattr(
        module, func,
        lambda session, doc, model=None, **kw: seen.update(**kw) or {"model": model, "tones": [], "periods": [], "chapters": []},
    )

    r = client.post(f"/document/5/chapter/1/{path}", json={})

    assert r.status_code == 200
    assert seen["chapter_position"] is None


@pytest.mark.parametrize(("path", "module", "func"), [
    ("detect_tone", tones, "refresh_document_tones"),
    ("detect_time_period", time_periods, "refresh_document_periods"),
])
def test_numbering_editor_keeps_the_position_and_asks_for_editor_numbering(client, monkeypatch, path, module, func):
    """`/ner/:id` numbers the preamble 0; the body says so and the position must reach the extractor untouched."""
    sess = MagicMock()
    # Headings only in text_md: reader numbering would start at 1 and refuse chapter 0.
    doc = Document(id=5, text="Cały tekst.", text_md=TEXT_MD_WITH_HEADING)
    sess.get.return_value = doc
    monkeypatch.setattr(crr, "get_scoped_session", lambda: sess)
    monkeypatch.setattr(cam, "default_model", lambda s, *_: "m")
    seen = {}
    monkeypatch.setattr(
        module, func,
        lambda session, doc, model=None, **kw: seen.update(**kw) or {"model": model, "tones": [], "periods": [], "chapters": []},
    )

    r = client.post(f"/document/5/chapter/0/{path}", json={"numbering": "editor"})

    assert r.status_code == 200
    assert seen["chapter_position"] == 0
    assert seen["editor_numbering"] is True
    stage = "tones" if path == "detect_tone" else "time_periods"
    assert doc.analysis_progress_marks["combined_checks"][stage] == {"0": True}


@pytest.mark.parametrize(("path", "module", "func"), [
    ("detect_tone", tones, "refresh_document_tones"),
    ("detect_time_period", time_periods, "refresh_document_periods"),
])
def test_reader_numbering_stays_the_default(client, monkeypatch, path, module, func):
    sess = MagicMock()
    sess.get.side_effect = lambda model, pk: Document(id=5, text_md=TEXT_MD_WITH_HEADING)
    monkeypatch.setattr(crr, "get_scoped_session", lambda: sess)
    monkeypatch.setattr(cam, "default_model", lambda s, *_: "m")
    seen = {}
    monkeypatch.setattr(
        module, func,
        lambda session, doc, model=None, **kw: seen.update(**kw) or {"model": model, "tones": [], "periods": [], "chapters": []},
    )

    assert client.post(f"/document/5/chapter/2/{path}", json={}).status_code == 200
    assert seen["chapter_position"] == 2
    assert seen["editor_numbering"] is False


@pytest.mark.parametrize(("extract", "module"), [
    ("extract_document_tones", tones),
    ("extract_document_periods", time_periods),
])
def test_editor_chapter_zero_is_the_whole_text_when_only_text_md_has_headings(monkeypatch, extract, module):
    """Doc 11311: `text` has no headings (the /ner page shows one chapter 0), `text_md` has two."""
    doc = Document(id=5, text="Cały tekst bez nagłówków.", text_md=TEXT_MD_WITH_HEADING)
    texts = []
    empty = [] if module is time_periods else None  # periods: a list, tone: one result or None

    def classify(text, *args, **kwargs):
        texts.append(text)
        return empty, {}

    monkeypatch.setattr(module, "classify_chapter", classify)

    result = getattr(module, extract)(None, doc, "m", chapter_position=0, editor_numbering=True)

    assert texts == ["Cały tekst bez nagłówków."]
    assert result["chapters"][0]["chapter_position"] == 0
    with pytest.raises(ValueError):
        getattr(module, extract)(None, doc, "m", chapter_position=0)


def test_detect_tone_without_a_model_uses_the_household_default(client, session, monkeypatch):
    seen = {}
    monkeypatch.setattr(cam, "default_model", lambda s, *_: "household")
    monkeypatch.setattr(
        tones, "refresh_document_tones",
        lambda sess, doc, model=None, **kw: seen.update(model=model) or {"model": model, "tones": [], "chapters": []},
    )

    assert client.post("/document/5/chapter/1/detect_tone", json={}).status_code == 200
    assert seen["model"] == "household"


def test_detect_time_period_returns_periods_under_time_periods(client, session, monkeypatch):
    _allow(monkeypatch, "picked")
    monkeypatch.setattr(
        time_periods, "refresh_document_periods",
        lambda *a, **k: {
            "model": "picked", "rows": [], "kept_previous": True,
            "periods": [{"chapter_position": 2, "position": 0, "subject_period_label": "A"}],
            "chapters": [{"invalid_json": 1}],
        },
    )

    body = client.post("/document/5/chapter/2/detect_time_period", json={"model": "picked"}).get_json()

    assert body["time_periods"][0]["subject_period_label"] == "A"
    assert body["kept_previous"] is True


@pytest.mark.parametrize("path", ["detect_tone", "detect_time_period"])
def test_a_model_outside_the_allowlist_is_refused(client, session, monkeypatch, path):
    _allow(monkeypatch, "ok")

    r = client.post(f"/document/5/chapter/1/{path}", json={"model": "arbitrary/provider-model"})

    assert r.status_code == 400
    session.commit.assert_not_called()


@pytest.mark.parametrize("path", ["detect_tone", "detect_time_period"])
def test_model_must_be_a_string(client, session, path):
    assert client.post(f"/document/5/chapter/1/{path}", json={"model": 7}).status_code == 400


@pytest.mark.parametrize(("path", "module", "func"), [
    ("detect_tone", tones, "refresh_document_tones"),
    ("detect_time_period", time_periods, "refresh_document_periods"),
])
def test_unknown_chapter_is_a_400_and_rolls_back(client, session, monkeypatch, path, module, func):
    monkeypatch.setattr(cam, "default_model", lambda s, *_: None)

    def boom(*args, **kwargs):
        raise ValueError("chapter 9 not found")

    monkeypatch.setattr(module, func, boom)

    r = client.post(f"/document/5/chapter/9/{path}", json={})

    assert r.status_code == 400
    session.rollback.assert_called_once()
    session.commit.assert_not_called()


def test_unknown_document_is_a_404(client, monkeypatch):
    sess = MagicMock()
    sess.get.return_value = None
    monkeypatch.setattr(crr, "get_scoped_session", lambda: sess)

    assert client.post("/document/5/chapter/1/detect_tone", json={}).status_code == 404


def test_refresh_keeps_the_stored_tone_when_the_model_failed(monkeypatch):
    sess = MagicMock()
    monkeypatch.setattr(tones, "extract_document_tones", lambda *a, **k: {"model": "m", "tones": [], "chapters": []})

    result = tones.refresh_document_tones(sess, SimpleNamespace(id=1), chapter_position=4, keep_previous_on_failure=True)

    assert result["kept_previous"] is True
    sess.execute.assert_not_called()


@pytest.mark.parametrize(("path", "module", "func"), [
    ("detect_tone", tones, "refresh_document_tones"),
    ("detect_time_period", time_periods, "refresh_document_periods"),
])
def test_unreachable_llm_provider_answers_502_not_a_generic_500(client, session, monkeypatch, path, module, func):
    """2026-12-18: CloudFerro reset the connection; the user got "Chapter analysis failed" with no hint."""
    import httpx
    from openai import APIConnectionError

    monkeypatch.setattr(cam, "default_model", lambda s, *_: "m")

    def boom(*a, **kw):
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid/chat/completions"))

    monkeypatch.setattr(module, func, boom)

    r = client.post(f"/document/5/chapter/2/{path}", json={})

    assert r.status_code == 502
    assert "unreachable" in r.get_json()["message"]
    session.rollback.assert_called()


def test_the_tone_has_a_choice_of_its_own(monkeypatch):
    stored = {cam.SETTING_KEY: "gemma"}
    monkeypatch.setattr(app_settings, "get_setting", lambda session, key: stored.get(key))
    monkeypatch.setattr(llm_model_registry, "is_selectable", lambda *_: True)

    assert cam.default_model(MagicMock()) == "gemma"
    assert cam.default_model(MagicMock(), "tone") == cam.DEFAULT_MODEL
