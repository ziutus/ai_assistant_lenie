"""Hostile actions with a country adjective ("rosyjskich ataków informacyjnych") and their relation proposals."""

import datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import select

from library import geopolitics_detect as detect
from library import geopolitics_service as svc
from library.concept_detection import find_concept_mentions
from library.country_adjectives import country_from_adjective
from library.db.models import Country, CountryRelationAssessment, GeoEvent
from library.hostile_action_mentions import detect_hostile_actions
from tests.unit.test_geopolitics_service import StubDocument, session  # noqa: F401 - fixture

EXAMPLE = ("W tej chwili Szwecja nie jest priorytetowym celem dla rosyjskich ataków informacyjnych typu FIMI. "
           "Powiedziałbym, że większe kraje Europy są atakowane znacznie częściej.")


@pytest.mark.parametrize(("word", "country"), [
    ("rosyjskich", "Rosja"), ("Rosyjską", "Rosja"), ("chińskich", "Chiny"), ("szwedzkim", "Szwecja"),
    ("informacyjnych", None),
])
def test_country_from_adjective(word, country):
    assert country_from_adjective(word) == country


@pytest.mark.parametrize("surface", [
    "ataki informacyjne", "ataków informacyjnych", "atakami informacyjnymi", "atak informacyjny",
    "atakiem informacyjnym", "atakach informacyjnych",
])
def test_concept_inflection(surface):
    concept = SimpleNamespace(id=1, name="ataki informacyjne", aliases=[])
    assert find_concept_mentions(f"Mowa o {surface} dzisiaj.", [concept])[0].surfaces == [surface]


@pytest.mark.parametrize(("text", "actors", "targets", "status"), [
    (EXAMPLE, ["Rosja"], ["Szwecja"], "low_priority"),
    ("Ataków informacyjnych Rosji na Ukrainę jest więcej.", ["Rosja"], ["Ukraina"], "stated"),
    ("Fala chińskich cyberataków przeciwko Stanom Zjednoczonym rośnie.", ["Chiny"], ["Stany Zjednoczone"], "stated"),
    ("Polska jest celem rosyjskich ataków hybrydowych.", ["Rosja"], ["Polska"], "stated"),
    ("Głównym celem rosyjskich kampanii dezinformacyjnych jest Polska.", ["Rosja"], ["Polska"], "stated"),
    ("Widać rosyjskie i białoruskie operacje wpływu wobec Polski i Litwy.",
     ["Rosja", "Białoruś"], ["Polska", "Litwa"], "stated"),
    ("Szwecja nie jest celem rosyjskich ataków informacyjnych.", ["Rosja"], ["Szwecja"], "negated"),
    ("Nie doszło do rosyjskich cyberataków na Polskę.", ["Rosja"], ["Polska"], "negated"),
    ("Obawiamy się rosyjskich cyberataków na Polskę.", ["Rosja"], ["Polska"], "hypothetical"),
    ("Czy to rosyjskie cyberataki na Polskę?", ["Rosja"], ["Polska"], "hypothetical"),
    ("Rosyjskie ataki informacyjne nasilają się w Europie.", ["Rosja"], [], "stated"),
    ("Doszło do rosyjskich cyberataków na Litwie.", ["Rosja"], [], "stated"),
])
def test_actor_target_and_status(text, actors, targets, status):
    found = detect_hostile_actions(text)
    assert [(item.actors, item.targets, item.status) for item in found] == [(actors, targets, status)]


@pytest.mark.parametrize("text", [
    "Były cyberataki i operacje informacyjne.",
    "Odpowiedzią może być tylko rosyjska kampania informacyjna.",
    "Rosjanie mówią o wojnie informacyjnej.",
])
def test_no_actor_or_not_hostile(text):
    assert detect_hostile_actions(text) == []


def _run(session, monkeypatch, doc_id, text, published=datetime.date(2026, 12, 27)):  # noqa: F811
    for slug, name, code in [("rosja", "Rosja", "RUS"), ("szwecja", "Szwecja", "SWE")]:
        if session.scalar(select(Country).where(Country.slug == slug)) is None:
            session.add(Country(slug=slug, name_pl=name, iso3=code, map_code=code))
    if session.get(StubDocument, doc_id) is None:
        session.add(StubDocument(id=doc_id, text_md=text, published_on=published))
    session.commit()
    monkeypatch.setattr(detect, "ai_ask", lambda *a, **kw: SimpleNamespace(response_text="[]", usage=None))
    summary = detect.detect_for_document(session, doc_id)
    session.commit()
    return summary


def test_proposes_once_and_keeps_a_rejection(session, monkeypatch):  # noqa: F811
    summary = _run(session, monkeypatch, 10, EXAMPLE)
    assert summary["assessments_proposed"] == 1
    assert summary["hostile_actions"][0]["outcomes"] == ["proposed"]
    row = session.scalars(select(CountryRelationAssessment)).one()
    assert (row.from_country.slug, row.to_country.slug, row.axis, row.score, row.status, row.detection_method) == (
        "rosja", "szwecja", "security", -1, "proposed", "rule")
    assert row.confidence <= svc.SINGLE_EVENT_CONFIDENCE_CAP
    assert "nie jest to cel priorytetowy" in row.rationale
    event = session.scalars(select(GeoEvent)).one()
    assert event.event_date is None and event.sources[0].anchor_quote in EXAMPLE

    assert _run(session, monkeypatch, 10, EXAMPLE)["hostile_actions"][0]["outcomes"] == ["known"]
    svc.decide_assessment(session, row.id, decision="reject", expected_version=row.version, user_id=None)
    session.commit()
    again = _run(session, monkeypatch, 11, "Szwecja jest celem rosyjskich ataków informacyjnych.",
                 published=datetime.date(2027, 1, 5))
    assert again["assessments_proposed"] == 0
    assert len(session.scalars(select(CountryRelationAssessment)).all()) == 1


@pytest.mark.parametrize(("text", "outcome"), [
    ("Rosyjskie ataki informacyjne nasilają się.", "no_target"),
    ("Szwecja nie jest celem rosyjskich ataków informacyjnych.", "negated"),
    ("W 2014 roku doszło do rosyjskich cyberataków na Szwecję.", "dated"),
])
def test_reports_without_proposing(session, monkeypatch, text, outcome):  # noqa: F811
    summary = _run(session, monkeypatch, 12, text)
    assert summary["hostile_actions"][0]["outcomes"] == [outcome]
    assert session.scalars(select(CountryRelationAssessment)).all() == []
    assert session.scalars(select(GeoEvent)).all() == []
