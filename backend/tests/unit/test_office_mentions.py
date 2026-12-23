"""Offline office vocabulary, dating, Wikidata and review API contracts."""
from datetime import date
from types import SimpleNamespace

import flask
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from library import office_holders as wd, office_mentions_service as svc, office_mention_routes as routes
from library.db.engine import Base
from library.db.models import Document, DocumentOfficeMention, DocumentTimePeriod, Person, PersonAlias
from library.office_vocabulary import detect_mentions


@compiles(JSONB, "sqlite")
def jsonb_sqlite(element, compiler, **kw):
    return "JSON"


@pytest.mark.parametrize("phrase,code,country", [
    ("premier Norwegii", "premier", "norwegia"),
    ("premierowi Norwegii", "premier", "norwegia"),
    ("premierem Wielkiej Brytanii", "premier", "wielka-brytania"),
    ("norweski premier", "premier", "norwegia"),
    ("norweskiemu premierowi", "premier", "norwegia"),
    ("kanclerzu Niemiec", "kanclerz", "niemcy"),
    ("austriackim kanclerzem", "kanclerz", "austria"),
    ("prezydentowi Francji", "prezydent", "francja"),
    *[(f"{word} Pentagonu", "us_secretary_of_defense", None) for word in ("szef", "szefa", "szefem", "szefowi")],
    ("sekretarzem obrony Stanów Zjednoczonych", "us_secretary_of_defense", None),
    ("minister obrony USA", "us_secretary_of_defense", None),
    ("sekretarz wojny USA", "us_secretary_of_defense", None),
])
def test_positive(phrase, code, country):
    text = f"Wczoraj spotkano {phrase}. Dziś nic."
    rows = detect_mentions(text)
    assert len(rows) == 1
    row = rows[0]
    assert (row["phrase"], row["office_code"], row["country_slug"]) == (phrase, code, country)
    assert text[row["start"]:row["end"]] == phrase
    assert row["anchor_quote"] == f"Wczoraj spotkano {phrase}."


@pytest.mark.parametrize("phrase", [
    "premiera filmu", "premier", "wicepremier Norwegii", "wiceprezydent Francji",
    "były premier Norwegii", "byłego norweskiego premiera", "była premier Norwegii",
    "ex-premier Norwegii", "przyszły premier Norwegii", "niedoszły premier Norwegii",
    "kandydat na prezydenta Francji", "kandydata na prezydenta Francji", "zastępca szefa Pentagonu",
    "prezydent elekt Francji", "prezydent Francji elekt", "prezydent Warszawy",
    "premier rozmawiał o Norwegii", "kanclerz Francji", "Norwegia wybrała premiera",
])
def test_negative(phrase):
    assert detect_mentions(phrase) == []


@pytest.mark.parametrize("sentence,year", [
    ("w 1945 był premier Norwegii", 1945), ("premier Norwegii w roku 1945", 1945),
    ("premier Norwegii 1945 r.", 1945), ("premier Norwegii 1945 roku", 1945),
    ("premier Norwegii 1574", 2026), ("premier Norwegii 1945", 2026),
    ("od 1945 do 1950 premier Norwegii", 2026), ("w 1574 premier Norwegii", 2026),
    ("w 2028 premier Norwegii", 2026), ("w 1945 i po 1945", 1945),
])
def test_explicit_year(sentence, year):
    result = svc.time_reference(sentence, None, date(2026, 11, 27))
    assert result[0].year == year
    assert result[2] == ("publication_date" if year == 2026 else "explicit_year")


def test_time_precedence():
    period = SimpleNamespace(confidence="high", subject_period_start_year=1939, subject_period_end_year=1945)
    publication = date(2026, 11, 27)
    assert svc.time_reference("w 1940", 1950, publication, period)[2] == "manual_year"
    assert svc.time_reference("w 1940", None, publication, period)[2] == "explicit_year"
    assert svc.time_reference("1574", None, publication, period)[2] == "chapter_period"
    period.confidence = "low"
    assert svc.time_reference("", None, publication, period)[2] == "publication_date"
    period.confidence, period.subject_period_end_year = "high", 2025
    assert svc.time_reference("", None, publication, period)[2] == "publication_date"
    assert svc.time_reference("", None, None)[2] == "unknown"
    with pytest.raises(ValueError):
        svc.time_reference("", True, publication)


@pytest.mark.parametrize("text,editor,expected", [
    ("Wstęp\n## Jeden\nTreść\n## Dwa\nTekst", 0, 1),
    ("Wstęp\n## Jeden\nTreść\n## Dwa\nTekst", 1, 2),
    ("Wstęp\n## Jeden\nTreść\n## Dwa\nTekst", 2, 3),
    ("## Jeden\nTreść\n## Dwa\nTekst", 1, 1),
    ("## Jeden\nTreść\n## Dwa\nTekst", 2, 2),
    ("Bez nagłówka", 0, None),
])
def test_chapter_numbering(text, editor, expected):
    assert svc.period_position(text, editor) == expected


def claim(qid="Q1", start=None, end=None, rank="normal"):
    qualifiers = {}
    for prop, value in (("P580", start), ("P582", end)):
        if value:
            qualifiers[prop] = [{"datavalue": {"value": {"time": f"+{value}T00:00:00Z", "precision": 11}}}]
    return {"rank": rank, "mainsnak": {"datavalue": {"value": {"id": qid}}}, "qualifiers": qualifiers}


def test_tenure_boundaries_and_preferred():
    a = claim(start="1940-01-01", end="1945-05-01")
    b = claim("Q2", "1945-05-01")
    old = claim("Q3", "1900-01-01", rank="deprecated")
    assert wd.select_claims([a, b, old], date(1945, 1, 1), date(1945, 12, 31)) == [a, b]
    assert wd.select_claims([a, b], date(1946, 1, 1), date(1946, 1, 1)) == [b]
    p = claim(rank="preferred")
    assert wd.select_claims([p], date(2026, 1, 1), date(2026, 1, 1)) == []
    assert wd.select_claims([p], date(2026, 1, 1), date(2026, 1, 1), True) == [p]
    assert wd.select_claims([p, claim("Q2", rank="preferred")], date(2026, 1, 1), date(2026, 1, 1), True) == []


def test_mocked_wikidata_and_cache(monkeypatch):
    wd._cache.clear()
    responses = iter([{"query": {"search": [{"title": "Q20"}]}},
                      {"entities": {"Q20": {"labels": {"pl": {"value": "NORWEGIA"}}}}}])
    monkeypatch.setattr(wd, "_request", lambda params: next(responses))
    entities = {"Q20": {"claims": {"P6": [claim(start="1940-01-01")]}},
                "Q1": {"labels": {"pl": {"value": "Jan Test"}}}}
    monkeypatch.setattr(wd, "get_entities", lambda ids: {qid: entities[qid] for qid in ids})
    result = wd.holders("premier", "Norwegia", date(1945, 1, 1), date(1945, 12, 31))
    assert result[0]["name"] == "Jan Test"
    result[0]["name"] = "Changed"
    assert wd.holders("premier", "Norwegia", date(1945, 1, 1), date(1945, 12, 31))[0]["name"] == "Jan Test"
    wd._cache.clear()


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[DocumentOfficeMention.__table__, DocumentTimePeriod.__table__])
    with engine.begin() as conn:
        for model in (Document, Person, PersonAlias):
            columns = ["id INTEGER PRIMARY KEY"] + [c.name for c in model.__table__.columns if c.name != "id"]
            conn.execute(text(f"CREATE TABLE {model.__tablename__} ({', '.join(columns)})"))
        conn.execute(text("INSERT INTO documents (id, document_type, text, published_on) VALUES "
                          "(1, 'webpage', 'W 1945 premier Norwegii przemawiał.', '2026-11-27')"))
    monkeypatch.setattr(svc, "holders", lambda *a, **kw: [dict(qid="Q1", name="Jan Test", start="1940-01-01", end=None)])
    with Session(engine) as db:
        yield db


def test_preserve_decisions_and_lookup_failure(session, monkeypatch):
    doc = session.get(Document, 1)
    svc.detect(session, doc, 0)
    row = session.scalar(select(DocumentOfficeMention))
    assert row.person_name == "Jan Test" and row.reference_year == 1945
    for status in ("confirmed", "rejected"):
        row.status = status
        session.flush()
        svc.detect(session, doc, 0)
        assert session.scalars(select(DocumentOfficeMention)).all() == [row]
        assert row.status == status
    row.status = "proposed"
    session.flush()
    def fail(*a, **kw):
        raise wd.OfficeLookupError("Wikidata niedostępna")
    monkeypatch.setattr(svc, "holders", fail)
    # The exception text stays in the log; the caller gets the fixed warning.
    assert svc.detect(session, doc, 0) == [f"premier Norwegii: {svc.LOOKUP_WARNING}"]
    row = session.scalar(select(DocumentOfficeMention))
    assert row.person_name is None and row.candidates == []


def test_routes(session, monkeypatch):
    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    app = flask.Flask(__name__)
    app.register_blueprint(routes.bp)
    client = app.test_client()
    assert len(client.get("/office_vocabulary").json) == 10
    assert client.get("/document/999/offices").status_code == 404
    assert client.get("/document/1/offices?chapter=no").status_code == 400
    assert client.post("/document/1/chapter/0/offices/detect").status_code == 200
    row = client.get("/document/1/offices?chapter=0").json["items"][0]
    identifier = row["id"]
    path = f"/office_mentions/{identifier}"
    assert client.post("/document/1/offices", json={"chapter_position": 0, "phrase": "premier Norwegii",
                      "office_code": "premier", "country_slug": "norwegia"}).status_code == 409
    assert client.post("/document/1/offices", json={"chapter_position": 0, "phrase": "brak",
                      "office_code": "premier", "country_slug": "norwegia"}).status_code == 400
    assert client.patch(path, json={"manual_year": 1939}).json["item"]["time_basis"] == "manual_year"
    assert client.patch(path, json={"manual_year": None}).json["item"]["time_basis"] == "explicit_year"
    assert client.patch(path, json={"manual_year": "1945"}).status_code == 400
    assert client.patch(path, json={"candidate_qid": "Q999"}).status_code == 400
    assert client.patch(path, json={"candidate_qid": "Q1", "status": "confirmed"}).status_code == 200
    added = client.post(path + "/add_person")
    assert added.status_code == 200
    pid = added.json["item"]["person_id"]
    assert client.post(path + "/add_person").json["item"]["person_id"] == pid
    assert client.patch(path, json={"person_id": pid}).status_code == 200
    assert client.patch(path, json={"status": "invalid"}).status_code == 400
    assert client.delete(path).status_code == 200
    assert client.get("/document/1/offices").json["items"] == []


def test_group_key_and_bulk_decision(session, monkeypatch):
    session.execute(text("UPDATE documents SET text = :t WHERE id = 1"),
                    {"t": "W 1945 premier Norwegii przemawiał. W 1945 norweski premier odpowiedział. "
                          "W 1950 premier Norwegii wyjechał."})
    doc = session.get(Document, 1)
    svc.detect(session, doc, 0)
    session.commit()  # the routes roll back on an error, as they do in production
    rows = session.scalars(select(DocumentOfficeMention).order_by(DocumentOfficeMention.id)).all()
    assert len(rows) == 3
    # The two 1945 mentions share a person and evidence; the 1950 one has other evidence.
    keys = [svc.group_key(r) for r in rows]
    assert keys[0] == keys[1] and keys[0] is not None and keys[2] not in (None, keys[0])
    rows[1].candidates = [{"qid": "Q1"}, {"qid": "Q2"}]
    assert svc.group_key(rows[1]) is None  # ambiguous mentions never merge
    rows[1].candidates = []
    rows[2].wikidata_qid = None
    assert svc.group_key(rows[2]) is None  # unresolved mentions never merge
    rows[2].status = "confirmed"
    assert svc.group_key(rows[2]) is None
    session.rollback()  # drop the in-memory edits above

    monkeypatch.setattr(routes, "get_scoped_session", lambda: session)
    app = flask.Flask(__name__)
    app.register_blueprint(routes.bp)
    client = app.test_client()
    url = "/document/1/offices/decide"
    ids = [rows[0].id, rows[1].id]
    for bad in ({"ids": ids}, {"ids": ids, "status": "proposed"}, {"ids": [], "status": "confirmed"},
                {"ids": [ids[0], ids[0]], "status": "confirmed"}, {"ids": ["1"], "status": "confirmed"},
                {"ids": [True], "status": "confirmed"}, {"ids": ids, "status": "confirmed", "x": 1},
                {"ids": list(range(1, 202)), "status": "confirmed"}):
        assert client.post(url, json=bad).status_code == 400, bad
    assert client.post("/document/999/offices/decide", json={"ids": ids, "status": "confirmed"}).status_code == 404
    # One unknown id rejects the whole request: nothing is changed.
    assert client.post(url, json={"ids": ids + [9999], "status": "confirmed"}).status_code == 404
    assert {r.status for r in rows} == {"proposed"}
    response = client.post(url, json={"ids": ids, "status": "rejected"})
    assert response.status_code == 200
    assert [i["status"] for i in response.json["items"]] == ["rejected", "rejected"]
    assert {r.id: r.status for r in rows} == {ids[0]: "rejected", ids[1]: "rejected", rows[2].id: "proposed"}


@pytest.mark.parametrize("sentence,phrase,code,country", [
    ("oraz wiceprzewodnicząca Izby Gmin Nusrat Ghani.", "wiceprzewodnicząca Izby Gmin", "deputy_speaker",
     "wielka-brytania"),
    ("Przewodniczący Parlamentu Europejskiego milczy.", "Przewodniczący Parlamentu Europejskiego", "speaker", None),
    ("Alicia Kearns, minister ds. bezpieczeństwa narodowego w brytyjskim gabinecie cieni, powiedziała.",
     "minister ds. bezpieczeństwa narodowego w brytyjskim gabinecie cieni", "minister", "wielka-brytania"),
    ("Spotkał go minister obrony Rosji.", "minister obrony Rosji", "minister", "rosja"),
    ("Mówi brytyjski wiceminister spraw zagranicznych.", "brytyjski wiceminister spraw zagranicznych",
     "deputy_minister", "wielka-brytania"),
    ("Zastępca ministra finansów odpowiada.", "Zastępca ministra finansów", "deputy_minister", None),
    ("— twierdzi rzecznik policji.", "rzecznik policji", "spokesperson", None),
    ("twierdzi rzecznik Ministerstwa Spraw Wewnętrznych Wielkiej Brytanii.", "rzecznik Ministerstwa Spraw Wewnętrznych Wielkiej Brytanii",
     "spokesperson", "wielka-brytania"),
    ("Ostrzegł szef MI5.", "szef MI5", "service_chief", "wielka-brytania"),
])
def test_functions(sentence, phrase, code, country):
    rows = detect_mentions(sentence)
    assert [(r["phrase"], r["office_code"], r["country_slug"]) for r in rows] == [(phrase, code, country)]


@pytest.mark.parametrize("sentence", [
    "byli ministrowie: sir Iain Duncan Smith", "były minister obrony Rosji", "były szef MI5", "minister przyszedł",
    "przewodniczący komisji", "szef firmy", "zastępca szefa MI5", "rzecznik tej sprawy",
])
def test_functions_negative(sentence):
    assert detect_mentions(sentence) == []
