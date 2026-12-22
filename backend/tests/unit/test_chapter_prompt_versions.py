"""Pre-migration prompt bytes and provenance for standalone chapter analysis."""

import json
from datetime import date
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy.exc import OperationalError

from library import combined_chapter_analysis, prompt_templates, time_periods, timeline_events
from library.db.models import InformationSource, PromptTemplate

_GOLDENS = json.loads((Path(__file__).parents[1] / "fixtures/chapter_prompt_goldens.json").read_text(encoding="utf-8"))
_FRAGMENT = "W marcu podpisano umowę. Polska i Niemcy. {{ text }}"
_REFERENCE = date(2026, 3, 10)
_HINTS = [{"entity_type": "date", "raw_text": "W marcu"}, {"entity_type": "time", "raw_text": '"po południu"'}]


@pytest.mark.parametrize("source", ["none", "published", "ingested"])
@pytest.mark.parametrize("with_hints", [False, True])
@pytest.mark.parametrize("knowledge", [False, True])
def test_timeline_builtin_request_matches_pre_migration_bytes(monkeypatch, source, with_hints, knowledge):
    task = prompt_templates.TASK_TIMELINE_EVENTS
    builtin = prompt_templates.builtin(task, task)
    ask = Mock(return_value=SimpleNamespace(response_text="[]", usage=None))
    monkeypatch.setattr(timeline_events, "ai_ask", ask)

    timeline_events.extract_fragment_events(
        _FRAGMENT, 1, "model", template=builtin, temporal_hints=_HINTS if with_hints else [],
        reference_date=_REFERENCE if source != "none" else None, reference_source=source, knowledge=knowledge,
    )

    assert sha256(ask.call_args.args[0].encode("utf-8")).hexdigest() == (
        _GOLDENS["timeline"][f"{source}-{int(with_hints)}-{int(knowledge)}"]
    )
    assert ask.call_args.kwargs["prompt_version"] == builtin.label
    assert "system_prompt" not in ask.call_args.kwargs


@pytest.mark.parametrize("has_date", [False, True])
def test_period_builtin_request_matches_pre_migration_bytes(monkeypatch, has_date):
    task = prompt_templates.TASK_TIME_PERIODS
    builtin = prompt_templates.builtin(task, task)
    monkeypatch.setattr(prompt_templates, "load_active_prompt", lambda *_args: builtin)
    ask = Mock(return_value=SimpleNamespace(response_text="[]", usage=None))
    monkeypatch.setattr(time_periods, "ai_ask", ask)

    time_periods.classify_fragment(_FRAGMENT, "model", reference_date=_REFERENCE if has_date else None)

    assert sha256(ask.call_args.args[0].encode("utf-8")).hexdigest() == _GOLDENS["periods"][str(int(has_date))]
    assert ask.call_args.kwargs["prompt_version"] == builtin.label
    assert "system_prompt" not in ask.call_args.kwargs


@pytest.mark.parametrize("full", [False, True])
def test_combined_prompt_keeps_pre_migration_wording(monkeypatch, full):
    monkeypatch.setattr(prompt_templates, "load_active_prompt", Mock(side_effect=AssertionError("standalone lookup")))
    task = prompt_templates.TASK_COMBINED_CHAPTER_ANALYSIS
    builtin = prompt_templates.builtin(task, task)
    geo = prompt_templates.builtin(prompt_templates.TASK_GEOPOLITICS, "event_extraction")
    component = combined_chapter_analysis.render_geopolitics(["polska", "niemcy"], _REFERENCE, geo) if full else None
    variables = combined_chapter_analysis.prompt_variables(
        _FRAGMENT, _HINTS if full else [], _REFERENCE if full else None, _REFERENCE if full else None,
        component,
    )
    prompt = prompt_templates.render_chapter_prompt(builtin, **variables)
    assert prompt.system is None
    assert sha256(prompt.user.encode("utf-8")).hexdigest() == _GOLDENS["combined"][str(int(full))]


def _activate(monkeypatch, task, user_template):
    template = PromptTemplate(id=12, task=task, variant=task, version=3, user_template=user_template, is_active=True)
    lookup = MagicMock()
    lookup.__enter__.return_value.scalar.return_value = template
    get_session = Mock(return_value=lookup)
    monkeypatch.setattr(prompt_templates, "get_session", get_session)
    return get_session


def test_standalone_timeline_persists_version_for_events_and_publications(monkeypatch):
    task = prompt_templates.TASK_TIMELINE_EVENTS
    lookup = _activate(monkeypatch, task, "Nowe zasady: {{ fragment }}")
    doc = SimpleNamespace(id=1, title="Dokument", text_md=None, text="W 2015 roku odbył się szczyt. Ukazała się książka.")
    candidates = [
        {"type": "event", "description": "Szczyt", "date_text": "2015 roku", "quote": "W 2015 roku odbył się szczyt."},
        {"type": "source", "description": "Książka", "date_text": "2015", "quote": "Ukazała się książka."},
    ]
    ask = Mock(return_value=SimpleNamespace(response_text=json.dumps(candidates), usage=None))
    monkeypatch.setattr(timeline_events, "ai_ask", ask)
    session = MagicMock()
    session.scalar.side_effect = [InformationSource(id=2, canonical_name="Książka"), None]

    result = timeline_events.refresh_document_events(session, doc, model="model")

    lookup.assert_called_once()
    assert ask.call_args.args == ("Nowe zasady: " + doc.text,)
    assert ask.call_args.kwargs["prompt_version"] == result["rows"][0].prompt_version == f"{task}-v3"
    assert session.add.call_args.args[0].prompt_version == f"{task}-v3"


@pytest.mark.parametrize("invalid", [False, True])
def test_period_fragments_use_one_version_for_merged_rows(monkeypatch, invalid):
    task = prompt_templates.TASK_TIME_PERIODS
    # The second fragment breaks this edited template before any model calls, triggering chapter-wide fallback.
    template = "{{ fragment }}" if not invalid else "{{ 1 // (fragment != 'Drugi.') }}"
    lookup = _activate(monkeypatch, task, template)
    monkeypatch.setattr(time_periods, "chapter_fragments", lambda *_args: (["Pierwszy.", "Drugi."], 0))
    ask = Mock(return_value=SimpleNamespace(response_text='[{"subject_period_label":"Współczesność"}]', usage=None))
    monkeypatch.setattr(time_periods, "ai_ask", ask)
    doc = SimpleNamespace(id=1, title="Dokument", text_md=None, text="Pierwszy. Drugi.")

    result = time_periods.refresh_document_periods(MagicMock(), doc, "model")

    expected = f"{task}-builtin" if invalid else f"{task}-v3"
    lookup.assert_called_once()
    assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [expected, expected]
    assert [row.prompt_version for row in result["rows"]] == [expected]
    if not invalid:
        assert [call.args[0] for call in ask.call_args_list] == ["Pierwszy.", "Drugi."]


def test_failed_template_lookup_uses_builtin_without_using_the_write_session(monkeypatch):
    task = prompt_templates.TASK_TIME_PERIODS
    monkeypatch.setattr(prompt_templates, "get_session", Mock(side_effect=OperationalError("", {}, Exception())))
    ask = Mock(return_value=SimpleNamespace(response_text='[{"subject_period_label":"Zimna wojna"}]', usage=None))
    monkeypatch.setattr(time_periods, "ai_ask", ask)
    session = MagicMock()
    doc = SimpleNamespace(id=1, title="Dokument", text_md=None, text="Zimna wojna.")

    result = time_periods.refresh_document_periods(session, doc, "model")

    session.rollback.assert_not_called()
    assert ask.call_args.kwargs["prompt_version"] == result["rows"][0].prompt_version == f"{task}-builtin"


def test_migration_is_the_single_head():
    scripts = ScriptDirectory(str(Path(__file__).parents[2] / "alembic"))
    head = scripts.get_current_head()  # raises when there is more than one head
    assert scripts.get_revision("7b9d1c4f6a82").down_revision == "c7e2a9f41b83"
    assert "7b9d1c4f6a82" in {r.revision for r in scripts.iterate_revisions(head, "base")}
    assert scripts.get_revision("4c6a9f2d8b71").down_revision == "e14c8b7d2a65"
    assert scripts.get_revision("e14c8b7d2a65").down_revision == "a6e31b7d4c92"
    assert scripts.get_revision("a6e31b7d4c92").down_revision == "e7a52f0b3d19"
