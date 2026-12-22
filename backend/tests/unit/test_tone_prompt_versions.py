"""Batch 4 prompt bytes and provenance for tones and highlighted passages."""

import json
from dataclasses import replace
from datetime import date
from hashlib import sha256
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.exc import OperationalError

from library import combined_chapter_analysis as combined
from library import prompt_templates as pt
from library import tone_spans, tones
from library.db.models import PromptTemplate

_GOLDENS = json.loads((Path(__file__).parents[1] / "fixtures/tone_prompt_goldens.json").read_text(encoding="utf-8"))
_FRAGMENT = "W marcu podpisano umowę. {{ text }}\r\nDruga linia.\n"
_TONE = {"emocja": "neutralny", "nacechowanie": "neutralne", "intensywnosc": "niska"}
_FIRST = "Pierwsze zdanie jest jasne."
_SECOND = "Drugie zdanie też jest jasne."


@pytest.mark.parametrize(("key", "task", "module", "analyse"), [
    ("tone", pt.TASK_TONE_CLASSIFICATION, tones, tones.classify_fragment),
    ("spans", pt.TASK_TONE_SPANS, tone_spans, tone_spans.detect_in_fragment),
])
def test_builtin_request_matches_pre_migration_bytes(monkeypatch, key, task, module, analyse):
    template = pt.builtin(task, task)
    monkeypatch.setattr(pt, "load_active_prompt", lambda *_: template)
    ask = Mock(return_value=SimpleNamespace(response_text="{}", usage=None))
    monkeypatch.setattr(module, "ai_ask", ask)

    analyse(_FRAGMENT, "model", document_id=5)

    assert sha256(ask.call_args.args[0].encode("utf-8")).hexdigest() == _GOLDENS[key]
    assert ask.call_args.kwargs["prompt_version"] == template.label
    assert ask.call_args.kwargs["operation"] == task
    assert "system_prompt" not in ask.call_args.kwargs


@pytest.mark.parametrize(
    ("publication", "reference", "hints", "countries"), product(range(2), range(2), range(2), range(3)),
)
def test_combined_keeps_pre_migration_prompt(monkeypatch, publication, reference, hints, countries):
    monkeypatch.setattr(pt, "load_active_prompt", Mock(side_effect=AssertionError("standalone lookup")))
    day = date(2026, 3, 10)
    geo = pt.builtin(pt.TASK_GEOPOLITICS, "event_extraction")
    if countries == 2:
        geo = replace(geo, system="Kraje: {{ countries }}")
    component = combined.render_geopolitics(["polska", "niemcy"], day if reference else None, geo) if countries else None
    variables = combined.prompt_variables(
        _FRAGMENT, [{"entity_type": "date", "raw_text": "W marcu"}] if hints else [],
        day if publication else None, day if reference else None, component,
    )
    task = pt.TASK_COMBINED_CHAPTER_ANALYSIS
    prompt = pt.render_chapter_prompt(pt.builtin(task, task), **variables)
    assert sha256(prompt.user.encode("utf-8")).hexdigest() == _GOLDENS["combined"][
        f"{publication}-{reference}-{hints}-{countries}"
    ]


def _activate(monkeypatch, task, user_template):
    template = PromptTemplate(id=12, task=task, variant=task, version=3, user_template=user_template, is_active=True)
    lookup = MagicMock()
    lookup.__enter__.return_value.scalar.return_value = template
    get_session = Mock(return_value=lookup)
    monkeypatch.setattr(pt, "get_session", get_session)
    return get_session


@pytest.mark.parametrize("lookup_result", ["active", "invalid", "failed"])
@pytest.mark.parametrize(("task", "module", "refresh"), [
    (pt.TASK_TONE_CLASSIFICATION, tones, tones.refresh_document_tones),
    (pt.TASK_TONE_SPANS, tone_spans, tone_spans.refresh_document_tone_spans),
])
def test_fragment_calls_and_stored_rows_share_the_rendered_version(monkeypatch, lookup_result, task, module, refresh):
    source = "{{ fragment }}"
    if lookup_result == "invalid":
        source = "{{ 1 // (fragment != '" + _SECOND + "') }}"
    lookup = _activate(monkeypatch, task, source)
    if lookup_result == "failed":
        lookup.side_effect = OperationalError("", {}, Exception())
    monkeypatch.setattr(module, "chapter_fragments", lambda *_: ([_FIRST, _SECOND], 0))
    if module is tones:
        answers = [_TONE, _TONE]
    else:
        answers = [[{"rola": "odstaje", "etykieta": "ironiczny", "cytat": fragment}] for fragment in (_FIRST, _SECOND)]
    ask = Mock(side_effect=[SimpleNamespace(response_text=json.dumps(answer), usage=None) for answer in answers])
    monkeypatch.setattr(module, "ai_ask", ask)
    session = MagicMock()
    doc = SimpleNamespace(id=1, title="Dokument", text_md=None, text=f"{_FIRST} {_SECOND}")

    result = refresh(session, doc, "model")

    label = f"{task}-v3" if lookup_result == "active" else f"{task}-builtin"
    lookup.assert_called_once()
    session.rollback.assert_not_called()
    assert [call.kwargs["prompt_version"] for call in ask.call_args_list] == [label, label]
    assert [row.prompt_version for row in result["rows"]] == [label] * (2 if module is tone_spans else 1)
    if lookup_result == "active":
        assert [call.args[0] for call in ask.call_args_list] == [_FIRST, _SECOND]


def test_core_tone_keeps_its_own_prompt_version(monkeypatch):
    task = pt.TASK_TONE_CLASSIFICATION
    _activate(monkeypatch, task, "{{ fragment }}")
    ask = Mock(return_value=SimpleNamespace(response_text=json.dumps(_TONE), usage=None))
    monkeypatch.setattr(tones, "ai_ask", ask)
    row = SimpleNamespace(prompt_version="tone_classification-v2")
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = [SimpleNamespace(quote=_FIRST)]
    session.execute.return_value.scalars.return_value.first.return_value = row
    doc = SimpleNamespace(id=1, title="Dokument", text_md=None, text=f"{_FIRST} {_SECOND * 20}")

    result = tone_spans.recompute_core_tone(session, doc, "model")

    assert _FIRST not in ask.call_args.args[0]
    assert row.prompt_version == "tone_classification-v2"
    assert result["core_tone"]["prompt_version"] == row.core_tone["prompt_version"] == ask.call_args.kwargs[
        "prompt_version"
    ] == "tone_classification-v3"
