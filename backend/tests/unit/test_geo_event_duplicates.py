"""Duplicate detection of proposed world events: the pairs doc 11365 produced on the NAS, and counterexamples."""

import datetime
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy.orm import sessionmaker

from library import geo_event_duplicates as dup
from library import geopolitics_detect as detect
from library import geopolitics_service as svc
from library.db.models import Country, GeoEvent
from tests.unit.geo_sqlite_support import create_schema, make_engine
from tests.unit.test_geopolitics_service import StubDocument, _StubBase

ESCAPE = (
    "Obaj mężczyźni, John Miller i Cui Guangha, następnie uciekli z aresztu domowego w Belgradzie i 4 sierpnia "
    "2025 r. wsiedli na pokład prywatnego odrzutowca lecącego do Pekinu, zanim zdążono ich ekstradować do Stanów "
    "Zjednoczonych."
)
ESCAPE_TAIL = "4 sierpnia 2025 r. wsiedli na pokład prywatnego odrzutowca lecącego do Pekinu"
PROTEST = "W marcu 2023 r. Miller zorganizował za 5,8 tys. dol. zainscenizowaną demonstrację przed Biblioteką."
APEC = "Zwerbowali oni dwie osoby w Stanach Zjednoczonych do realizacji spisku przeciwko dysydentowi w 2023 r."
MARSALEK = "rosyjski szpieg Jan Marsalek twierdził w październiku 2021 r., iż pomógł doprowadzić do upadku Kurza"
OTHER_PROTEST = "W marcu 2024 r. w Tajpej odbyła się kolejna demonstracja."
TEXT = "\n".join([ESCAPE, PROTEST, APEC, MARSALEK, OTHER_PROTEST])


@pytest.fixture
def session(monkeypatch):
    engine = make_engine()
    create_schema(engine)
    _StubBase.metadata.create_all(engine)
    monkeypatch.setattr(svc, "Document", StubDocument)
    monkeypatch.setattr(dup.prompt_templates, "get_active", lambda s, task, variant: dup.prompt_templates.builtin(task, variant))
    with sessionmaker(bind=engine)() as s:
        for slug, code in [
            ("chiny", "CHN"), ("rosja", "RUS"), ("wielka-brytania", "GBR"), ("stany-zjednoczone", "USA"),
            ("tajwan", "TWN"), ("austria", "AUT"),
        ]:
            s.add(Country(slug=slug, name_pl=slug, iso3=code, map_code=code))
        s.add(StubDocument(id=1, text_md=TEXT))
        s.add(StubDocument(id=2, text_md=TEXT))
        s.commit()
        yield s


def _judge(monkeypatch, choose=lambda report, candidates: None):
    """Stub the model: ``choose(report, candidates)`` returns the id to answer with."""
    calls = []

    def fake(prompt, **kwargs):
        report = json.loads(prompt.split("NOWA PROPOZYCJA:\n")[1].split("\n\nKANDYDACI:")[0])
        candidates = json.loads(prompt.split("KANDYDACI:\n")[1].split("\n\nFormat:")[0])
        calls.append((report, candidates, kwargs))
        return SimpleNamespace(response_text=json.dumps({"same_as": choose(report, candidates)}), usage=None)

    monkeypatch.setattr(dup, "ai_ask", fake)
    return calls


def _item(title, quote, date, countries, **over):
    participants = [{"country": slug, "role": role} for slug, role in countries]
    date_text = {
        ESCAPE: "4 sierpnia 2025 r.", ESCAPE_TAIL: "4 sierpnia 2025 r.",
        PROTEST: "W marcu 2023 r.", APEC: "w 2023 r.",
        MARSALEK: "w październiku 2021 r.", OTHER_PROTEST: "W marcu 2024 r.",
    }.get(quote)
    return {"title": title, "description": title, "date": date, "date_text": date_text, "quote": quote,
            "participants": participants, "relation": None, **over}


def _run(session, *items, doc_id=1):
    summary = detect.detection_summary(doc_id, "m", "event_extraction-builtin")
    detect.store_fragment_candidates(
        session, list(items), svc.normalize_text(TEXT).casefold(), summary,
        reference=datetime.date(2026, 12, 22), user_id=None,
    )
    session.commit()
    return summary


def _count(session):
    return session.query(GeoEvent).count()


CHN_TWN = [("chiny", "actor"), ("tajwan", "target")]
CHN_USA = [("chiny", "actor"), ("stany-zjednoczone", "location")]
RUS_AUT = [("rosja", "actor"), ("austria", "target")]


def test_same_report_with_a_corrected_date_is_not_created_again(session, monkeypatch):
    """171 = 174: the first run dated it with the day the article was added, a later one read March 2023."""
    calls = _judge(monkeypatch)
    title = "Organizacja demonstracji przeciwko prezydentce Tajwanu"
    event, _ = svc.create_event(
        session, title=title, event_date="2026-12-22", participants=CHN_TWN,
        status="proposed", source={"document_id": 1, "quote": PROTEST},
    )
    session.commit()
    again = _run(session, _item(title, PROTEST, "2023-03", CHN_TWN))
    assert again["events_existing"] == 1 and again["event_ids"] == [event.id]
    assert _count(session) == 1 and not calls
    assert session.query(GeoEvent).one().event_date == datetime.date(2026, 12, 22)  # nothing is overwritten


@pytest.mark.parametrize(
    "first, second, quote, date, countries",
    [
        # 179 = 182
        ("Spisek przeciwko dysydentowi chińskiemu", "Spisek przeciwko dysydentowi chińskiego rządu", APEC,
         "2023-11", CHN_USA),
        # 180 = 183
        ("Działania szpiegowskie Jana Marsaleka", "Działalność szpiegowska Jana Marsaleka", MARSALEK,
         "2021-10", RUS_AUT),
    ],
)
def test_same_passage_reworded_title_needs_no_model(session, monkeypatch, first, second, quote, date, countries):
    calls = _judge(monkeypatch)
    _run(session, _item(first, quote, date, countries))
    out = _run(session, _item(second, quote, date, countries))
    event = session.query(GeoEvent).one()
    assert out["events_existing"] == 1 and out["events_created"] == 0 and not calls
    assert {alias.alias for alias in event.aliases} == {first, second}


def test_the_escape_reported_three_ways_becomes_one_event(session, monkeypatch):
    """169 = 178 = 181: other titles, other countries and only a part of the passage, so the model decides."""
    calls = _judge(monkeypatch, lambda report, candidates: candidates[0]["id"])
    first = _run(session, _item("Ucieczka Millera i Cui do Pekinu", ESCAPE, "2025-08-04",
                                [("chiny", "actor"), ("stany-zjednoczone", "target"), ("wielka-brytania", "target")]))
    second = _run(session, _item("Ucieczka agentów do Chin", ESCAPE_TAIL, "2025-08-04",
                                 [("stany-zjednoczone", "affected"), ("chiny", "host")]))
    third = _run(session, _item("Aresztowanie i ucieczka agentów do Chin", ESCAPE_TAIL, "2025-08-04",
                                [("stany-zjednoczone", "actor"), ("chiny", "location")]))
    assert _count(session) == 1 and len(calls) == 2
    assert second["event_ids"] == third["event_ids"] == first["event_ids"]
    event = session.query(GeoEvent).one()
    assert [source.anchor_quote for source in event.sources] == [ESCAPE]  # the tail is a part of it, not a second source
    assert event.title == "Ucieczka Millera i Cui do Pekinu" and event.status == "proposed"
    assert set(event.review_prompt_versions.values()) == {"world_event_duplicate_check-builtin"}
    assert calls[0][2]["prompt_version"] == "world_event_duplicate_check-builtin"
    assert calls[0][2]["operation"] == "geopolitics_duplicate_check" and calls[0][2]["model"] == "m"


@pytest.mark.parametrize(
    "first, second",
    [
        ("Aresztowanie Millera i Cui", "Ucieczka Millera i Cui do Pekinu"),
        ("Spotkanie Millera z Cui w Belgradzie", "Lot Millera i Cui do Pekinu"),
    ],
)
def test_two_events_of_one_passage_stay_apart_when_the_model_says_so(session, monkeypatch, first, second):
    calls = _judge(monkeypatch)
    out = _run(session, *[_item(title, ESCAPE, "2025-08-04", CHN_USA) for title in (first, second)])
    assert out["events_created"] == 2 and _count(session) == 2 and len(calls) == 1


def test_same_title_on_another_date_from_another_passage_is_another_event(session, monkeypatch):
    calls = _judge(monkeypatch)
    _run(session, _item("Demonstracja przeciwko Tajwanowi", PROTEST, "2023-03", CHN_TWN))
    _run(session, _item("Demonstracja przeciwko Tajwanowi", OTHER_PROTEST, "2024-03", CHN_TWN), doc_id=2)
    assert _count(session) == 2 and not calls


def test_opposite_roles_are_left_to_the_model(session, monkeypatch):
    calls = _judge(monkeypatch)
    _run(session, _item("Sankcje Chin na Rosję", APEC, "2023-11", [("chiny", "actor"), ("rosja", "target")]))
    _run(session, _item("Sankcje Rosji na Chiny", APEC, "2023-11", [("rosja", "actor"), ("chiny", "target")]))
    assert _count(session) == 2 and len(calls) == 1


def test_an_event_of_another_document_is_found_and_cited(session, monkeypatch):
    _judge(monkeypatch, lambda report, candidates: candidates[0]["id"])
    _run(session, _item("Ucieczka Millera i Cui do Pekinu", ESCAPE, "2025-08-04", CHN_USA))
    out = _run(session, _item("Miller i Cui zbiegli do Chin", ESCAPE_TAIL, "2025-08", CHN_USA), doc_id=2)
    assert out["events_existing"] == 1 and _count(session) == 1
    assert {source.document_id for source in session.query(GeoEvent).one().sources} == {1, 2}


def test_a_rejected_duplicate_does_not_come_back(session, monkeypatch):
    calls = _judge(monkeypatch)
    first = _run(session, _item("Działania szpiegowskie Jana Marsaleka", MARSALEK, "2021-10", RUS_AUT))
    event = session.get(GeoEvent, first["event_ids"][0])
    svc.set_event_status(session, event, "rejected", None)
    session.commit()
    out = _run(session, _item("Działalność szpiegowska Jana Marsaleka", MARSALEK, "2021-10", RUS_AUT))
    assert out["events_created"] == 0 and _count(session) == 1 and not calls
    assert session.query(GeoEvent).one().status == "rejected"


def test_a_live_event_is_preferred_over_a_rejected_copy(session, monkeypatch):
    """A reader rejected one of two stored duplicates: the next report cites the one that was kept."""
    _judge(monkeypatch)
    title = "Organizacja demonstracji przeciwko prezydentce Tajwanu"
    ids = []
    for date, status in (("2023-03-01", "rejected"), ("2023-03-02", "confirmed")):
        event, _ = svc.create_event(
            session, title=title, event_date=date, participants=[("chiny", "actor"), ("tajwan", "target")],
            status=status, source={"document_id": 1, "quote": PROTEST},
        )
        ids.append(event.id)
    out = _run(session, _item(title, PROTEST, "2023-03", CHN_TWN), doc_id=2)
    assert out["event_ids"] == [ids[1]] and _count(session) == 2


@pytest.mark.parametrize("answer", ['{"same_as": 999}', "tak, to to samo", '{"same_as": "1"}', ""])
def test_an_unusable_answer_matches_nothing(session, monkeypatch, answer):
    monkeypatch.setattr(dup, "ai_ask", lambda prompt, **kw: SimpleNamespace(response_text=answer, usage=None))
    _run(session, _item("Aresztowanie Millera", ESCAPE, "2025-08-04", CHN_USA))
    out = _run(session, _item("Ucieczka Millera", ESCAPE, "2025-08-04", CHN_USA))
    assert out["events_created"] == 1 and _count(session) == 2


def test_a_failed_model_call_still_stores_the_proposal(session, monkeypatch):
    def boom(prompt, **kwargs):
        raise ConnectionError("provider down")

    monkeypatch.setattr(dup, "ai_ask", boom)
    _run(session, _item("Aresztowanie Millera", ESCAPE, "2025-08-04", CHN_USA))
    assert _run(session, _item("Ucieczka Millera", ESCAPE, "2025-08-04", CHN_USA))["events_created"] == 1


def test_events_without_a_shared_country_are_not_offered(session, monkeypatch):
    calls = _judge(monkeypatch)
    _run(session, _item("Demonstracja", PROTEST, "2025-08-04", CHN_TWN))
    _run(session, _item("Upadek rządu", MARSALEK, "2025-08-04", RUS_AUT), doc_id=2)
    assert not calls
