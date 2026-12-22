import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from library.article_tagging import confirm_person_with_llm
from library.content_period import chapter_texts, historical_periods
from library.country_gazetteer import count_country_mentions, detect_countries
from library.historical_state_gazetteer import canonical_historical_state_name

TEXT = "Wstęp o dziś.\n\n## Wojna\n\nPiłsudski wydał rozkaz.\n\n## Dziś\n\nTusk mówi."


def _doc(**kwargs):
    values = {"id": 1, "text": TEXT, "text_md": None, "published_on": datetime.date(2026, 5, 1), "ingested_at": None}
    return SimpleNamespace(**{**values, **kwargs})


def _row(position, start, end, confidence="high"):
    return SimpleNamespace(chapter_position=position, subject_period_start_year=start,
                           subject_period_end_year=end, confidence=confidence)


def _session(*rows):
    session = MagicMock()
    session.scalars.return_value = list(rows)
    return session


def test_chapters_are_numbered_like_the_editor():
    assert list(chapter_texts(_doc())) == [0, 1, 2]


def test_only_chapters_mentioning_the_name_count():
    session = _session(_row(1, 1918, 1939), _row(2, 2025, 2026))
    assert historical_periods(session, _doc(), ["Piłsudski"]) == ["1918–1939"]
    assert historical_periods(session, _doc(), ["Tusk"]) == []


def test_recent_period_is_kept_next_to_history():
    session = _session(_row(1, -50, -44), _row(1, 2026, 2026))
    assert historical_periods(session, _doc(), ["Piłsudski"]) == ["50 p.n.e.–44 p.n.e.", "czasy bieżące"]


def test_text_without_chapters_uses_every_row():
    assert historical_periods(_session(_row(None, 1944, 1944)), _doc(text="Bór wydał rozkaz."), ["Bór"]) == ["1944"]


def test_lookup_failure_gives_no_hint():
    session = MagicMock()
    session.scalars.side_effect = RuntimeError("db")
    assert historical_periods(session, _doc(), ["Tusk"]) == []


def test_periods_reach_the_person_prompt_only_when_given():
    candidates = [{"qid": "Q1", "label": "Jan Nowak", "description": "oficer"}]
    with patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text="Q1")) as ask:
        confirm_person_with_llm("Jan Nowak", "t", "Jan Nowak", candidates, periods=["1939–1945"])
        confirm_person_with_llm("Jan Nowak", "t", "Jan Nowak", candidates)
    with_periods, without = (call.args[0] for call in ask.call_args_list)
    assert "1939–1945" in with_periods
    assert "OKRESY" not in without


def test_former_states_are_not_read_as_present_countries():
    text = "Austro-Węgry i Czechosłowacja, armia austro-węgierska, czechosłowacki rząd."
    assert detect_countries(text) == []
    assert not count_country_mentions(text)
    assert {c.name_pl for c in detect_countries("Węgry i Czechy")} == {"Czechy", "Węgry"}


def test_new_former_states_are_recognized():
    assert canonical_historical_state_name("Austro-Węgier") == "Austro-Węgry"
    assert canonical_historical_state_name("Imperium Osmańskiego") == "Imperium Osmańskie"
    assert canonical_historical_state_name("III Rzeszy") == "III Rzesza"
    assert canonical_historical_state_name("Prus") is None
