import datetime
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import flask
import pytest
from sqlalchemy import Date, Integer, String, Text, inspect

from imports import extract_events
from library import chunk_review_routes, prompt_templates, timeline_events
from library.db.models import DocumentEvent
from library.timeline_events import normalize_date_text, resolve_month_adjective_date, validate_fragment_events


def _timeline_prompt(*args, **kwargs):
    task = prompt_templates.TASK_TIMELINE_EVENTS
    return prompt_templates.render(prompt_templates.builtin(task, task).user, **timeline_events.prompt_variables(*args, **kwargs))


def fake_usage(usage_log_id=1, total_tokens=1):
    """Duck-typed UsageRecord for tests that stub ai_ask() directly."""
    return SimpleNamespace(
        usage_log_id=usage_log_id,
        total_tokens=total_tokens,
        cost=SimpleNamespace(total_cost=None, currency=None, status=SimpleNamespace(value="unknown")),
    )


def test_truncated_response_recovers_complete_objects():
    raw = '[{"date_text": "2020", "description": "Pierwsze", "quote": "Cytat"}, {"date_text": "2021"'

    assert timeline_events.parse_events_response(raw) == [
        {"date_text": "2020", "description": "Pierwsze", "quote": "Cytat"}
    ]


def test_truncated_response_without_complete_object_returns_empty_list():
    assert timeline_events.parse_events_response('[{"date_text": "2020"') == []


def test_valid_json_response_is_parsed_without_changes():
    payload = [{"date_text": "2020", "description": "Wydarzenie", "quote": "Cytat"}]

    assert timeline_events.parse_events_response(json.dumps(payload)) == payload


def test_timeline_prompt_includes_ner_hints_without_treating_them_as_events():
    prompt = _timeline_prompt(
        "Spotkanie odbyło się 17 września 1939.",
        [{"entity_type": "date", "raw_text": "17 września 1939"}],
    )

    assert 'date: "17 września 1939"' in prompt
    assert "wyłącznie jako wskazówki" in prompt


def test_invalid_json_is_counted_in_fragment_report(monkeypatch):
    fragment = "W 2020 wydarzyło się pierwsze wydarzenie."
    raw = json.dumps([{
        "date_text": "2020",
        "description": "Pierwsze wydarzenie.",
        "quote": "W 2020 wydarzyło się pierwsze wydarzenie.",
    }])[:-1] + ', {"date_text": "2021"'
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=raw, usage=fake_usage()),
    )

    events, report = timeline_events.extract_fragment_events(fragment, 1, "model")

    assert len(events) == 1
    assert report["invalid_json"] == 1


def test_invalid_json_is_summed_in_chapter_report(monkeypatch):
    reports = iter([
        {
            "rejected_without_quote": 0,
            "rejected_without_date": 0,
            "invalid_json": 1,
            "llm_calls": 1,
            "usage_log_ids": [1],
            "llm_tokens": 10,
            "llm_cost_amount": None,
            "llm_cost_currency": None,
            "llm_cost_status": "unknown",
        },
        {
            "rejected_without_quote": 0,
            "rejected_without_date": 0,
            "invalid_json": 0,
            "llm_calls": 1,
            "usage_log_ids": [2],
            "llm_tokens": 10,
            "llm_cost_amount": None,
            "llm_cost_currency": None,
            "llm_cost_status": "unknown",
        },
    ])
    monkeypatch.setattr(
        timeline_events,
        "_chapters_for_document",
        lambda *_args, **_kwargs: [{"position": 47, "title": "Rozdział", "text": "tekst"}],
    )
    monkeypatch.setattr(timeline_events, "split_timeline_fragments", lambda _text: ["jeden", "dwa"])
    monkeypatch.setattr(
        timeline_events,
        "extract_fragment_events",
        lambda *_args, **_kwargs: ([], next(reports)),
    )

    result = timeline_events.extract_document_events(None, SimpleNamespace(), model="model")

    assert result["chapters"][0]["invalid_json"] == 1
    assert result["chapters"][0]["usage_log_ids"] == [1, 2]
    assert result["chapters"][0]["llm_tokens"] == 20


@pytest.mark.parametrize(
    "wrapper",
    [lambda payload: payload, lambda payload: f"```json\n{payload}\n```"],
)
def test_llm_response_parsing_with_optional_markdown_fence(monkeypatch, wrapper):
    fragment = "17 września 1939 Niemcy zaatakowały Polskę."
    payload = json.dumps([
        {
            "date_text": "17 września 1939",
            "description": "Niemcy zaatakowały Polskę.",
            "quote": "Niemcy zaatakowały Polskę.",
        }
    ], ensure_ascii=False)
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=wrapper(payload), usage=fake_usage(total_tokens=42)),
    )

    events, report = timeline_events.extract_fragment_events(fragment, 3, "test-model")

    assert len(events) == 1
    assert events[0]["chapter_position"] == 3
    assert events[0]["event_date"] == datetime.date(1939, 9, 17)
    assert report["llm_calls"] == 1
    assert report["llm_tokens"] == 42


def test_quote_outside_fragment_is_rejected(monkeypatch):
    payload = json.dumps([
        {
            "date_text": "1997",
            "description": "Opis wydarzenia.",
            "quote": "Tego cytatu nie ma w tekście.",
        }
    ])
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=payload, usage=fake_usage()),
    )

    events, report = timeline_events.extract_fragment_events("W 1997 wydarzyło się coś innego.", 1, "model")

    assert events == []
    assert report["rejected_without_quote"] == 1
    assert report["rejected_without_date"] == 0


@pytest.mark.parametrize(
    ("date_text", "precision", "event_date", "sort_year"),
    [
        ("17 września 1939", "day", datetime.date(1939, 9, 17), 1939),
        ("w marcu 1939 r.", "month", datetime.date(1939, 3, 1), 1939),
        ("1997", "year", datetime.date(1997, 1, 1), 1997),
        ("1914 rok", "year", datetime.date(1914, 1, 1), 1914),
        ("966", "year", datetime.date(966, 1, 1), 966),
        ("lata 90.", "decade", datetime.date(1990, 1, 1), 1990),
        ("XIX wieku", "century", datetime.date(1801, 1, 1), 1850),
        ("1918-1939", "year", datetime.date(1918, 1, 1), 1918),
        ("w latach 1918–1939", "year", datetime.date(1918, 1, 1), 1918),
        ("lata 1988 — 1998", "year", datetime.date(1988, 1, 1), 1988),
        ("luty 2024 r.", "month", datetime.date(2024, 2, 1), 2024),
        ("styczeń 2024 r.", "month", datetime.date(2024, 1, 1), 2024),
        ("sierpień 2023 r.", "month", datetime.date(2023, 8, 1), 2023),
    ],
)
def test_polish_date_normalization(date_text, precision, event_date, sort_year):
    result = timeline_events.normalize_date_text(date_text)

    assert result is not None
    assert result["date_precision"] == precision
    assert result["event_date"] == event_date
    assert result["sort_year"] == sort_year


def test_year_range_has_end_of_last_year():
    result = timeline_events.normalize_date_text("1918-1939")

    assert result is not None
    assert result["event_date_end"] == datetime.date(1939, 12, 31)


def test_compact_day_month_uses_publication_year():
    result = timeline_events.normalize_date_text("09.04", datetime.date(2026, 4, 9))

    assert result is not None
    assert result["event_date"] == datetime.date(2026, 4, 9)
    assert result["date_precision"] == "day"


@pytest.mark.parametrize(
    ("date_text", "reference", "expected"),
    [
        ("22 listopada", datetime.date(2026, 12, 1), datetime.date(2026, 11, 22)),
        ("22 listopada", datetime.date(2026, 1, 10), datetime.date(2025, 11, 22)),
        ("1 grudnia", datetime.date(2026, 12, 1), datetime.date(2026, 12, 1)),
    ],
)
def test_day_and_month_without_year_uses_reference_date(date_text, reference, expected):
    result = timeline_events.normalize_date_text(date_text, reference)

    assert result is not None
    assert result["event_date"] == expected
    assert result["date_precision"] == "day"
    assert result["sort_year"] == expected.year


@pytest.mark.parametrize(
    ("date_text", "precision", "start", "end"),
    [
        # Reference: Wednesday 2026-12-16.
        ("we wtorek", "day", "2026-12-15", "2026-12-15"),
        ("we wtorek wieczorem czasu miejscowego", "day", "2026-12-15", "2026-12-15"),
        ("w środę", "day", "2026-12-16", "2026-12-16"),
        ("w ubiegłą środę", "day", "2026-12-09", "2026-12-09"),
        ("w czwartek", "day", "2026-12-10", "2026-12-10"),
        ("wczoraj", "day", "2026-12-15", "2026-12-15"),
        ("w zeszłym tygodniu", "day", "2026-12-07", "2026-12-13"),
        ("w listopadzie", "month", "2026-11-01", "2026-11-30"),
        ("listopadzie", "month", "2026-11-01", "2026-11-30"),
        ("w styczniu", "month", "2026-01-01", "2026-01-31"),
        ("od stycznia", "month", "2026-01-01", "2026-01-31"),
        ("w listopadzie ubiegłego roku", "month", "2025-11-01", "2025-11-30"),
        ("15 grudnia wieczorem", "day", "2026-12-15", "2026-12-15"),
        ("od 6 do 12 grudnia", "day", "2026-12-06", "2026-12-12"),
        ("2-10 grudnia 2026", "day", "2026-12-02", "2026-12-10"),
        ("między 2 a 10 grudnia", "day", "2026-12-02", "2026-12-10"),
    ],
)
def test_dates_counted_back_from_the_publication_date(date_text, precision, start, end):
    result = timeline_events.normalize_date_text(date_text, datetime.date(2026, 12, 16))

    assert result is not None
    assert result["date_precision"] == precision
    assert (result["event_date"].isoformat(), result["event_date_end"].isoformat()) == (start, end)


@pytest.mark.parametrize("date_text", ["w przyszły wtorek", "czerwca", "do czerwca", "wciąż trwa", "od 12 do 6 maja"])
def test_vague_or_future_expressions_stay_undated(date_text):
    assert timeline_events.normalize_date_text(date_text, datetime.date(2026, 12, 16)) is None


def test_relative_date_needs_a_reference_date():
    assert timeline_events.normalize_date_text("we wtorek") is None


def test_relative_date_is_marked_in_the_description():
    events, _ = timeline_events.validate_fragment_events(
        [{"date_text": "we wtorek", "description": "Narada.", "quote": "We wtorek odbyła się narada."}],
        "We wtorek odbyła się narada.", 1, reference_date=datetime.date(2026, 12, 16),
    )

    assert events[0]["description"] == "Narada." + timeline_events.DATE_FROM_REFERENCE_NOTE


def test_day_and_month_without_year_needs_reference_date():
    assert timeline_events.normalize_date_text("22 listopada") is None
    assert timeline_events.normalize_date_text("31 listopada", datetime.date(2026, 12, 1)) is None


def test_event_without_year_in_text_is_kept_and_marked(monkeypatch):
    fragment = "22 listopada Ukraińcy zatopili go w porcie w Bengazi za pomocą dronów morskich."
    payload = json.dumps([
        {
            "type": "event",
            "date_text": "22 listopada",
            "description": "Ukraińcy zatopili okręt w porcie w Bengazi.",
            "quote": "22 listopada Ukraińcy zatopili go w porcie w Bengazi",
        }
    ], ensure_ascii=False)
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=payload, usage=fake_usage()),
    )

    events, report = timeline_events.extract_fragment_events(
        fragment, 0, "model", reference_date=datetime.date(2026, 12, 1),
    )

    assert report["rejected_without_date"] == 0
    assert len(events) == 1
    assert events[0]["event_date"] == datetime.date(2026, 11, 22)
    assert events[0]["description"].endswith(timeline_events.YEAR_FROM_REFERENCE_NOTE)


def test_dateparser_result_with_unrelated_year_is_rejected(monkeypatch):
    monkeypatch.setattr(timeline_events.dateparser, "parse", lambda *_args, **_kwargs: datetime.datetime(112, 1, 1))

    assert timeline_events.normalize_date_text("około 1914 roku") is None


def test_grounded_quote_normalizes_typographic_dashes(monkeypatch):
    fragment = "W latach 1918–1939 państwo przechodziło liczne przemiany."
    payload = json.dumps([
        {
            "date_text": "1918-1939",
            "description": "Państwo przechodziło liczne przemiany.",
            "quote": "W latach 1918-1939 państwo przechodziło liczne przemiany.",
        }
    ], ensure_ascii=False)
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=payload, usage=fake_usage()),
    )

    events, report = timeline_events.extract_fragment_events(fragment, 1, "model")

    assert len(events) == 1
    assert report["rejected_without_quote"] == 0


@pytest.mark.parametrize(
    ("quote", "fragment"),
    [
        ('Autor powiedział "tak".', "Autor powiedział „tak”."),
        ("Historia d'Artagnana.", "Historia d’Artagnana."),
    ],
)
def test_grounded_quote_normalizes_typographic_quotes_and_apostrophes(quote, fragment):
    assert timeline_events._quote_is_grounded(quote, fragment)


@pytest.mark.parametrize(
    ("quote", "fragment"),
    [
        # doc #11355: the text carries reader markers, the model quotes the sentence without them
        (
            "W grudniu 2012 r. Epstein przyjechał do Oslo na zaproszenie księżnej.",
            "W grudniu 2012 r. Epstein [link3] przyjechał do Oslo na zaproszenie księżnej.",
        ),
        (
            "kiedy Mette-Marit utrzymywała kontakty z Jeffreyem Epsteinem.",
            "2016 r., kiedy Mette-Marit utrzymywała kontakty z Jeffreyem Epsteinem [link1].",
        ),
        ("Zdjęcie z wizyty.", "Zdjęcie [img2] z wizyty."),
    ],
)
def test_quote_is_grounded_ignoring_reader_markers(quote, fragment):
    assert timeline_events._quote_is_grounded(quote, fragment)


def test_quote_with_a_marker_is_still_compared_to_the_text():
    assert not timeline_events._quote_is_grounded(
        "Epstein wyjechał z Oslo.", "Epstein [link3] przyjechał do Oslo."
    )


@pytest.mark.parametrize(
    ("date_text", "precision", "event_date", "event_date_end"),
    [
        ("2012-12", "month", datetime.date(2012, 12, 1), datetime.date(2012, 12, 31)),
        ("2026-02", "month", datetime.date(2026, 2, 1), datetime.date(2026, 2, 28)),
        ("2026-02-14", "day", datetime.date(2026, 2, 14), datetime.date(2026, 2, 14)),
    ],
)
def test_iso_date_text_is_normalized(date_text, precision, event_date, event_date_end):
    result = timeline_events.normalize_date_text(date_text)

    assert result is not None
    assert result["date_precision"] == precision
    assert result["event_date"] == event_date
    assert result["event_date_end"] == event_date_end
    assert result["sort_year"] == event_date.year


@pytest.mark.parametrize("date_text", ["2026-13", "2026-02-30", "2026-00"])
def test_impossible_iso_date_stays_undated(date_text):
    assert timeline_events.normalize_date_text(date_text) is None


def test_event_with_markers_in_text_and_iso_date_is_kept(monkeypatch):
    fragment = "W grudniu 2012 r. Epstein [link3] przyjechał do Oslo na zaproszenie księżnej."
    payload = json.dumps([
        {
            "type": "event",
            "date_text": "2012-12",
            "description": "Jeffrey Epstein przyjechał do Oslo na zaproszenie księżnej.",
            "quote": "W grudniu 2012 r. Epstein przyjechał do Oslo na zaproszenie księżnej.",
        }
    ], ensure_ascii=False)
    monkeypatch.setattr(
        timeline_events,
        "ai_ask",
        lambda *_args, **_kwargs: SimpleNamespace(response_text=payload, usage=fake_usage()),
    )

    events, report = timeline_events.extract_fragment_events(fragment, 0, "model")

    assert len(events) == 1
    assert events[0]["date_precision"] == "month"
    assert events[0]["event_date"] == datetime.date(2012, 12, 1)
    assert report["rejected_without_quote"] == 0
    assert report["rejected_without_date"] == 0


def test_extract_events_configures_stdout_as_utf8(monkeypatch):
    stdout = MagicMock()
    monkeypatch.setattr(extract_events.sys, "stdout", stdout)

    extract_events._configure_stdout_utf8()

    stdout.reconfigure.assert_called_once_with(encoding="utf-8")


def test_refresh_uses_replace_semantics(monkeypatch):
    session = MagicMock()
    doc = SimpleNamespace(id=9204)
    extracted = {
        "model": "model",
        "chapters": [],
        "events": [
            {
                "chapter_position": 37,
                "date_text": "1997",
                "event_date": datetime.date(1997, 1, 1),
                "event_date_end": datetime.date(1997, 12, 31),
                "date_precision": "year",
                "sort_year": 1997,
                "description": "Wydarzenie.",
                "anchor_quote": "W 1997 wydarzenie.",
            }
        ],
    }
    monkeypatch.setattr(timeline_events, "extract_document_events", lambda *_args, **_kwargs: extracted)

    result = timeline_events.refresh_document_events(session, doc)

    session.execute.assert_called_once()
    delete_sql = str(session.execute.call_args.args[0])
    assert "DELETE FROM document_events" in delete_sql
    session.add_all.assert_called_once()
    row = session.add_all.call_args.args[0][0]
    assert row.document_id == 9204
    assert row.chapter_position == 37
    assert result["rows"] == [row]


class TestEditorChapterNumbering:
    """/ner/:id numbers chapters with the preamble as 0; detect_events must use the same numbers."""

    @staticmethod
    def _doc(text):
        return SimpleNamespace(text=text, text_md=None, title="Tytuł")

    def test_preamble_is_chapter_zero(self):
        doc = self._doc("Wstęp tekstu.\n\n## Pierwszy\nTreść jeden.\n\n## Drugi\nTreść dwa.\n")

        chapters = timeline_events._chapters_for_document(doc, 0, editor_numbering=True)

        assert chapters == [{"position": 0, "title": "Tytuł", "text": "Wstęp tekstu.\n\n"}]

    def test_h2_chapters_are_not_shifted_by_the_preamble(self):
        doc = self._doc("Wstęp tekstu.\n\n## Pierwszy\nTreść jeden.\n\n## Drugi\nTreść dwa.\n")

        first = timeline_events._chapters_for_document(doc, 1, editor_numbering=True)[0]
        second = timeline_events._chapters_for_document(doc, 2, editor_numbering=True)[0]

        assert first["title"] == "Pierwszy" and "Treść jeden." in first["text"]
        assert second["title"] == "Drugi" and "Treść dwa." in second["text"]

    def test_article_without_headings_is_chapter_zero(self):
        doc = self._doc("Cały artykuł bez nagłówków.")

        chapters = timeline_events._chapters_for_document(doc, 0, editor_numbering=True)

        assert chapters[0]["position"] == 0 and chapters[0]["text"] == "Cały artykuł bez nagłówków."

    def test_unknown_chapter_raises(self):
        doc = self._doc("## Jedyny\nTreść.\n")

        with pytest.raises(ValueError):
            timeline_events._chapters_for_document(doc, 3, editor_numbering=True)

    def test_without_the_flag_numbering_is_unchanged(self):
        doc = self._doc("Wstęp.\n\n## Pierwszy\nTreść.\n")

        with pytest.raises(ValueError):
            timeline_events._chapters_for_document(doc, 0)


def test_document_event_orm_model():
    mapper = inspect(DocumentEvent)
    columns = mapper.mapper.columns

    assert DocumentEvent.__tablename__ == "document_events"
    assert set(columns.keys()) == {
        "id",
        "document_id",
        "chapter_position",
        "event_date",
        "event_date_end",
        "date_precision",
        "date_text",
        "sort_year",
        "description",
        "anchor_quote",
        "prompt_version",
        "ignored_at",
        "review_requested_at",
        "review_comment",
        "review_details",
        "created_at",
    }
    assert isinstance(columns["event_date"].type, Date)
    assert isinstance(columns["sort_year"].type, Integer)
    assert isinstance(columns["date_precision"].type, String)
    assert isinstance(columns["description"].type, Text)
    assert list(columns["document_id"].foreign_keys)[0].target_fullname == "documents.id"
    assert "idx_document_events_document_sort_year" in {index.name for index in DocumentEvent.__table__.indexes}


def test_document_events_endpoint(monkeypatch):
    row = DocumentEvent(
        document_id=7,
        chapter_position=2,
        date_text="1997",
        event_date=datetime.date(1997, 1, 1),
        event_date_end=datetime.date(1997, 12, 31),
        date_precision="year",
        sort_year=1997,
        description="Wydarzenie.",
        anchor_quote="W 1997 wydarzenie.",
        prompt_version="timeline_event_extraction-v3",
    )
    query = MagicMock()
    # document filter, then the filter that hides dismissed proposals
    query.filter.return_value.filter.return_value.order_by.return_value.all.return_value = [row]
    session = MagicMock()
    session.get.return_value = SimpleNamespace(
        id=7, enrichment_run_at=None, title="Tytuł", published_on=None, text="W 1997 wydarzenie.", text_md=None,
    )
    session.query.return_value = query
    monkeypatch.setattr(chunk_review_routes, "get_scoped_session", lambda: session)
    app = flask.Flask(__name__)
    app.register_blueprint(chunk_review_routes.bp)

    response = app.test_client().get("/document/7/events")

    assert response.status_code == 200
    assert response.get_json()["events"] == [
        {
            "id": None,
            "world_events": [],
            "date_text": "1997",
            "event_date": "1997-01-01",
            "event_date_end": "1997-12-31",
            "date_precision": "year",
            "sort_year": 1997,
            "description": "Wydarzenie.",
            "anchor_quote": "W 1997 wydarzenie.",
            "chapter_position": 2,
            "ignored": False,
            "review_requested": False,
            "review_comment": None,
            "prompt_version": "timeline_event_extraction-v3",
            "context": "",
        }
    ]


# --- knowledge mode: the model supplies the year of a historical event the text only names -------------------------

MUNICH_FRAGMENT = "Wall Street Journal proponuje raczej Monachium 38, czyli porozumienie Londynu, Paryża i Berlina."


def _ask_returning(monkeypatch, items):
    prompts = []

    def fake_ask(prompt, *_args, **_kwargs):
        prompts.append(prompt)
        return SimpleNamespace(response_text=json.dumps(items), usage=fake_usage())

    monkeypatch.setattr(timeline_events, "ai_ask", fake_ask)
    return prompts


def _munich(**extra):
    return {
        "type": "event", "date_text": "Monachium 38", "description": "Porozumienie monachijskie.",
        "quote": "proponuje raczej Monachium 38", **extra,
    }


def test_default_prompt_forbids_outside_knowledge_and_has_no_year_field():
    prompt = _timeline_prompt("Tekst.")

    assert "Nie dodawaj wiedzy zewnętrznej ani nie zgaduj dat." in prompt
    assert '"year"' not in prompt
    assert prompt_templates.KNOWLEDGE_RULE not in prompt


def test_knowledge_prompt_allows_the_year_from_the_model_and_asks_for_the_field():
    prompt = _timeline_prompt("Tekst.", knowledge=True)

    assert prompt_templates.KNOWLEDGE_RULE in prompt
    assert '"year": 1938 lub null' in prompt
    assert "Nie dodawaj wiedzy zewnętrznej ani nie zgaduj dat." not in prompt
    assert "Poza ustalaniem roku" in prompt


def test_without_knowledge_mode_a_named_event_without_a_year_is_rejected(monkeypatch):
    _ask_returning(monkeypatch, [_munich(year=1938)])

    events, report = timeline_events.extract_fragment_events(MUNICH_FRAGMENT, 1, "model")

    assert events == []
    assert report["rejected_without_date"] == 1 and report["knowledge_dates"] == 0


def test_knowledge_mode_takes_the_year_from_the_model_and_says_so(monkeypatch):
    prompts = _ask_returning(monkeypatch, [_munich(year=1938)])

    events, report = timeline_events.extract_fragment_events(MUNICH_FRAGMENT, 1, "model", knowledge=True)

    assert prompt_templates.KNOWLEDGE_RULE in prompts[0]
    assert len(events) == 1
    event = events[0]
    assert event["sort_year"] == 1938 and event["date_precision"] == "year"
    assert event["event_date"] == datetime.date(1938, 1, 1) and event["event_date_end"] == datetime.date(1938, 12, 31)
    assert event["date_text"] == "Monachium 38"  # the wording of the text stays
    assert event["description"].endswith(timeline_events.KNOWLEDGE_YEAR_NOTE)
    assert report["knowledge_dates"] == 1 and report["rejected_without_date"] == 0


@pytest.mark.parametrize("year", [None, "", "około 1938", 3, 99999, True, 1.5, [1938]])
def test_knowledge_mode_ignores_an_unusable_year(monkeypatch, year):
    _ask_returning(monkeypatch, [_munich(year=year)])

    events, report = timeline_events.extract_fragment_events(MUNICH_FRAGMENT, 1, "model", knowledge=True)

    assert events == []
    assert report["rejected_without_date"] == 1 and report["knowledge_dates"] == 0


def test_a_date_read_from_the_text_wins_over_the_models_year(monkeypatch):
    fragment = "To jest kongres westfalski 1648 rok czy właśnie pokój westfalski."
    _ask_returning(monkeypatch, [{
        "type": "event", "date_text": "1648 rok", "description": "Kongres westfalski.",
        "quote": "kongres westfalski 1648 rok", "year": 1700,
    }])

    events, report = timeline_events.extract_fragment_events(fragment, 1, "model", knowledge=True)

    assert [e["sort_year"] for e in events] == [1648]
    assert timeline_events.KNOWLEDGE_YEAR_NOTE not in events[0]["description"]
    assert report["knowledge_dates"] == 0


def test_a_year_from_the_model_still_needs_a_verbatim_quote(monkeypatch):
    _ask_returning(monkeypatch, [_munich(year=1938, quote="cytat, którego nie ma w tekście")])

    events, report = timeline_events.extract_fragment_events(MUNICH_FRAGMENT, 1, "model", knowledge=True)

    assert events == [] and report["rejected_without_quote"] == 1


def test_an_empty_date_text_falls_back_to_the_year_for_display(monkeypatch):
    _ask_returning(monkeypatch, [_munich(date_text="", year=1938)])

    events, _report = timeline_events.extract_fragment_events(MUNICH_FRAGMENT, 1, "model", knowledge=True)

    assert events[0]["date_text"] == "1938"


_NVIDIA_QUOTE = (
    "jego administracja interweniowała, żeby przywrócić Jensena Huanga na stanowisko dyrektora Nvidii, "
    "była obawa przed załamaniem finansowym na wzór kryzysu 2008 roku."
)


def test_date_of_a_comparison_is_not_the_event_date():
    candidate = {"date_text": "2008 roku", "description": "Interwencja w sprawie Nvidii.", "quote": _NVIDIA_QUOTE}

    events, report = timeline_events.validate_fragment_events([candidate], _NVIDIA_QUOTE, 2)

    assert events == []
    assert report["rejected_comparison_date"] == 1 and report["rejected_without_date"] == 0


def test_comparison_date_is_kept_in_the_knowledge_mode():
    candidate = {"date_text": "2008 roku", "description": "Kryzys finansowy.", "quote": _NVIDIA_QUOTE}

    events, _ = timeline_events.validate_fragment_events([candidate], _NVIDIA_QUOTE, 2, knowledge=True)

    assert len(events) == 1


@pytest.mark.parametrize("date_text, quote, expected", [
    ("2008 roku", "Grozi nam załamanie jak w 2008 roku.", True),
    ("2008", "kryzys porównywalny z tym z 2008 roku", True),
    ("1938", "ustępstwo niczym w 1938, mówią krytycy", True),
    ("2014 roku", "po tym jak w 2014 roku Rosja zajęła Krym", False),
    ("2014 roku", "tak jak w 2014 roku, kiedy Rosja zajęła Krym", False),
    ("2008 roku", "W 2008 roku upadł bank, a dziś grozi nam kryzys jak w 2008 roku.", False),
    ("2008 roku", "Lehman Brothers upadł w 2008 roku.", False),
])
def test_is_comparison_date(date_text, quote, expected):
    assert timeline_events.is_comparison_date(date_text, quote) is expected


def test_timeline_prompt_states_the_comparison_rule():
    assert prompt_templates.COMPARISON_RULE in _timeline_prompt("Tekst.")


def test_timeline_prompt_states_the_future_target_rule():
    # Doc 11351: "zamknąć jej drogę do prezydentury w wyborach w 2028 roku" dated the Senate verdict to 2028.
    rule = prompt_templates.FUTURE_TARGET_RULE
    assert "do wyborów w 2028 roku" in rule
    assert rule in _timeline_prompt("Tekst.")
    assert rule in _timeline_prompt("Tekst.", knowledge=True)


def test_fraction_taken_from_another_sentence_is_not_a_date():
    # Doc 11351: "2/3" came from "wymaganej większości 2/3", not from the quote of the verdict.
    fragment = "Senat pozbawił Sarę Duterte urzędu. Wymagana była większość 2/3 głosów."
    events, report = timeline_events.validate_fragment_events(
        [{"date_text": "2/3", "description": "Senat pozbawił Sarę Duterte urzędu.",
          "quote": "Senat pozbawił Sarę Duterte urzędu."}],
        fragment, 12, reference_date=datetime.date(2026, 12, 18),
    )

    assert events == []
    assert report["rejected_without_date"] == 1


def test_numeric_date_written_in_the_quote_is_kept():
    fragment = "Spotkanie odbędzie się 2/3 w Brukseli."
    events, _ = timeline_events.validate_fragment_events(
        [{"date_text": "2/3", "description": "Spotkanie w Brukseli.", "quote": "Spotkanie odbędzie się 2/3 w Brukseli."}],
        fragment, 1, reference_date=datetime.date(2026, 1, 10),
    )

    assert events[0]["event_date"] == datetime.date(2026, 3, 2)


def test_year_from_ingestion_date_is_not_called_a_publication_date():
    """Doc 11354 had no published_on: the year came from the ingestion day, and the note said "publikacji"."""
    quote = "do pierwszego zdarzenia miało dojść 17 października w Hammersmith"
    candidate = {"date_text": "17 października", "description": "Zgłoszenie gwałtu.", "quote": quote}
    events, _ = timeline_events.validate_fragment_events(
        [candidate], quote, 0, reference_date=datetime.date(2026, 12, 21),
        reference_source=timeline_events.REFERENCE_INGESTED,
    )
    assert events[0]["event_date"] == datetime.date(2026, 10, 17)
    assert events[0]["description"].endswith(timeline_events.YEAR_FROM_INGESTION_NOTE)
    assert "publikacji" not in events[0]["description"].split(". ", 1)[-1].replace("brak daty publikacji", "")

    events, _ = timeline_events.validate_fragment_events(
        [candidate], quote, 0, reference_date=datetime.date(2026, 12, 21),
    )
    assert events[0]["description"].endswith(timeline_events.YEAR_FROM_REFERENCE_NOTE)


def test_reference_source_follows_published_on():
    from types import SimpleNamespace

    assert timeline_events.event_reference_source(SimpleNamespace(published_on=datetime.date(2026, 12, 20))) == "published"
    assert timeline_events.event_reference_source(SimpleNamespace(published_on=None)) == "ingested"
    prompt = _timeline_prompt(
        "x", None, datetime.date(2026, 12, 21), False, timeline_events.REFERENCE_INGESTED,
    )
    assert "data dodania dokumentu do bazy" in prompt


@pytest.mark.parametrize("date_text, anchor, precision, start, end", [
    ("Miesiąc później", "grudniu 2012 r.", "month", datetime.date(2013, 1, 1), datetime.date(2013, 1, 31)),
    ("dwa lata wcześniej", "2016 r.", "year", datetime.date(2014, 1, 1), datetime.date(2014, 12, 31)),
    ("rok później", "14 lutego 2012 r.", "month", datetime.date(2013, 2, 1), datetime.date(2013, 2, 28)),
    ("Tydzień później", "28 grudnia 2012 r.", "day", datetime.date(2013, 1, 4), datetime.date(2013, 1, 4)),
])
def test_offset_date_is_counted_from_the_anchor(date_text, anchor, precision, start, end):
    quote = f"{date_text} wróciła."
    result = timeline_events.resolve_offset_date(date_text, anchor, quote, f"Było to: {anchor} {quote}")
    assert (result["date_precision"], result["event_date"], result["event_date_end"]) == (precision, start, end)


@pytest.mark.parametrize("date_text, anchor, fragment", [
    ("Dwa dni później", "grudniu 2012 r.", "W grudniu 2012 r. przyjechał. Dwa dni później wróciła."),
    ("Miesiąc później", "2012 r.", "W 2012 r. przyjechał. Miesiąc później wróciła."),
    ("Kilka miesięcy później", "grudniu 2012 r.", "W grudniu 2012 r. przyjechał. Kilka miesięcy później wróciła."),
    ("Miesiąc później", "grudniu 2012 r.", "Miesiąc później wróciła. Potem, w grudniu 2012 r., przyjechał."),
    ("Miesiąc później", "maju 2011 r.", "W grudniu 2012 r. przyjechał. Miesiąc później wróciła."),
])
def test_offset_date_that_cannot_be_counted_stays_undated(date_text, anchor, fragment):
    quote = f"{date_text} wróciła."
    assert timeline_events.resolve_offset_date(date_text, anchor, quote, fragment) is None


def test_offset_event_is_kept_and_says_where_the_date_comes_from():
    fragment = "W grudniu 2012 r. Epstein [link3] przyjechał. Miesiąc później spędziła cztery dni na Florydzie."
    events, report = timeline_events.validate_fragment_events([{
        "type": "event", "date_text": "Miesiąc później", "relative_to": "grudniu 2012 r.",
        "description": "Spędziła cztery dni na Florydzie.",
        "quote": "Miesiąc później spędziła cztery dni na Florydzie.",
    }], fragment, 0, reference_date=datetime.date(2026, 12, 21))

    assert report["rejected_without_date"] == 0
    assert events[0]["event_date"] == datetime.date(2013, 1, 1)
    assert events[0]["description"].endswith(
        "(data wyliczona z tekstu: „Miesiąc później” względem „grudniu 2012 r.”)"
    )


@pytest.mark.parametrize(("date_text", "quote", "expected"), [
    ("marcowej", "W marcowej rozmowie z norweską telewizją publiczną przyznała.", datetime.date(2026, 3, 1)),
    ("W marcowej rozmowie", "W marcowej rozmowie z telewizją przyznała.", datetime.date(2026, 3, 1)),
    ("grudniowym", "Po grudniowym [link1] szczycie w Brukseli.", datetime.date(2026, 12, 1)),
    ("lipcowych", "Po lipcowych rosyjskich atakach na Kijów.", datetime.date(2026, 7, 1)),
    ("ubiegłorocznej marcowej", "W ubiegłorocznej marcowej debacie.", datetime.date(2025, 3, 1)),
    ("marcowej", "W ubiegłorocznej marcowej debacie.", datetime.date(2025, 3, 1)),
    ("listopadowym", "Walczył w powstaniu listopadowym.", None),
    ("październikowej", "Po rewolucji październikowej wyjechał.", None),
    ("majowym", "Po majowym przewrocie objął urząd.", None),
    ("marcowych", "Po marcowych wydarzeniach wyjechał z Polski.", None),
    ("marcowej", "Przed marcową rozmową milczała.", None),
])
def test_month_adjective_dates(date_text, quote, expected):
    result = resolve_month_adjective_date(date_text, quote, datetime.date(2026, 12, 22))
    assert (result and result["event_date"]) == expected


def test_month_adjective_event_is_kept_with_year_note():
    quote = "W marcowej rozmowie z telewizją przyznała, że żałuje."
    events, report = validate_fragment_events(
        [{"date_text": "marcowej", "description": "Przyznała, że żałuje.", "quote": quote}],
        quote, 0, reference_date=datetime.date(2027, 1, 5), reference_source="ingested",
    )
    assert report["rejected_without_date"] == 0
    assert events[0]["event_date"] == datetime.date(2026, 3, 1)
    assert "rok ustalony z daty dodania" in events[0]["description"]


@pytest.mark.parametrize("date_text, start, end", [
    ("wiosną 2026 r.", (2026, 3, 1), (2026, 5, 31)),
    ("latem 2025", (2025, 6, 1), (2025, 8, 31)),
    ("jesienią 2024 roku", (2024, 9, 1), (2024, 11, 30)),
    ("w zimie 2023 r.", (2023, 1, 1), (2023, 12, 31)),
])
def test_a_season_with_a_year_is_a_date(date_text, start, end):
    result = timeline_events.normalize_date_text(date_text)

    assert result["date_precision"] == "year"
    assert (result["event_date"], result["event_date_end"]) == (datetime.date(*start), datetime.date(*end))


@pytest.mark.parametrize("date_text", ["wiosną", "tej wiosny"])
def test_a_season_without_a_year_is_not_guessed(date_text):
    assert timeline_events.normalize_date_text(date_text, datetime.date(2026, 12, 16)) is None


def test_a_quote_differing_in_its_first_letter_case_is_kept_as_the_text_spells_it():
    fragment = "Wiadomości przesłano w kwietniu 2021 r."

    events, report = validate_fragment_events(
        [{"date_text": "kwietnia 2021 r.", "description": "x", "quote": "wiadomości przesłano w kwietniu 2021 r."}],
        fragment, 0,
    )

    assert report["rejected_without_quote"] == 0
    assert events[0]["anchor_quote"] == fragment



def test_one_broken_object_does_not_lose_the_rest_of_the_answer():
    raw = '''[{"date_text": "2020", "quote": "a"},
    {"type": "event": "event", "date_text": "2021", "quote": "b"},
    {"date_text": "2022", "quote": "c"}]'''

    assert [item["date_text"] for item in timeline_events.parse_events_response(raw)] == ["2020", "2022"]


@pytest.mark.parametrize("has_previous", [True, False])
def test_an_unreadable_answer_does_not_delete_previous_events(monkeypatch, has_previous):
    from library import document_event_sources

    monkeypatch.setattr(document_event_sources, "save_detected_publications", lambda *_: [])
    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    session.scalars.return_value.first.return_value = 1 if has_previous else None

    result = timeline_events.store_document_events(
        session, SimpleNamespace(id=1, enrichment_run_at=None), {"events": [], "chapters": [{"invalid_json": 1}]},
    )

    assert bool(result.get("kept_previous")) is has_previous
    assert session.execute.called is not has_previous


def test_a_period_added_to_the_quote_of_a_longer_sentence_is_ignored():
    events, _ = validate_fragment_events(
        [{"date_text": "2023 r.", "description": "x", "quote": "W 2023 r. był szczyt."}],
        "W 2023 r. był szczyt - podaje policja.", 0,
    )

    assert events[0]["anchor_quote"] == "W 2023 r. był szczyt"


def test_quotation_marks_the_model_puts_around_a_quote_are_ignored():
    events, _ = validate_fragment_events(
        [{"date_text": "2023 r.", "description": "x", "quote": "„W 2023 r. był szczyt”."}],
        "Rzecznik: W 2023 r. był szczyt - podaje policja.", 0,
    )

    assert events[0]["anchor_quote"] == "W 2023 r. był szczyt"


@pytest.mark.parametrize("text, year", [("W tym roku", 2026), ("w bieżącym roku", 2026), ("w ubiegłym roku", 2025)])
def test_relative_year_is_counted_from_the_reference_date(text, year):
    result = normalize_date_text(text, datetime.date(2026, 12, 24))

    assert (result["date_precision"], result["event_date"], result["event_date_end"]) == (
        "year", datetime.date(year, 1, 1), datetime.date(year, 12, 31),
    )


def test_relative_year_needs_a_reference_date():
    assert normalize_date_text("w tym roku") is None


def test_quote_without_the_bold_markers_of_the_text_is_grounded():
    fragment = "W tym roku promował także **koncepcję tzw. wysuniętego odstraszania,** która dopuszcza rozmieszczenie."
    candidate = {
        "date_text": "W tym roku", "description": "Macron promował wysunięte odstraszanie",
        "quote": "W tym roku promował także koncepcję tzw. wysuniętego odstraszania",
    }

    events, report = validate_fragment_events([candidate], fragment, 0, reference_date=datetime.date(2026, 12, 24))

    assert report["rejected_without_quote"] == 0
    assert [(event["date_precision"], event["sort_year"]) for event in events] == [("year", 2026)]
