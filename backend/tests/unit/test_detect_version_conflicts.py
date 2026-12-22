import datetime
import json

import pytest

from library.pr_analysis import analyze, parse_answer, parse_document_date, parse_wikidata_date

TEXT = ("Według stacji usunięcia miała żądać sama księżna. "
        "Dwór przedstawił inną wersję: zabiegał o to król Jan III [link0].")
FIRST = "usunięcia miała żądać sama księżna"
SECOND = "zabiegał o to król Jan III."


def _answer(second_quote=SECOND):
    return json.dumps({"conflicts": [{"act": "usunięcie zapisów", "versions": [
        {"actor": "księżna", "actor_person": None, "quote": FIRST},
        {"actor": "król", "actor_person": "Jan III", "told_by": "dwór", "quote": second_quote},
    ]}], "techniques": [{"code": "wymyślona", "quote": FIRST}]})


def _lookup(died):
    return lambda name: {"qid": "Q1", "label": name, "description": "król", "died": died}


def _document(**extra):
    return {"document_type": "webpage", "text_md": TEXT, "published_on": "2026-12-18", **extra}


def test_ungrounded_version_drops_the_conflict():
    result = parse_answer(_answer("król przyznał się do wszystkiego"), TEXT)
    assert result["conflicts"] == []
    assert result["rejected"] == 2  # the invented quote and the unknown technique code


def test_dead_actor_is_signalled_only_when_death_precedes_publication():
    ask = lambda prompt, model: _answer()  # noqa: E731
    dead = analyze(_document(), "m", ask, _lookup(datetime.date(2026, 8, 28)))
    assert [s["person"] for s in dead["absent_actor"]] == ["Jan III"]
    for died in (None, datetime.date(2026, 12, 20)):
        assert analyze(_document(), "m", ask, _lookup(died))["absent_actor"] == []


def test_private_documents_are_never_sent():
    def ask(prompt, model):
        raise AssertionError("model must not be called")

    with pytest.raises(ValueError):
        analyze(_document(document_type="email"), "m", ask)


def test_wikidata_failure_keeps_grounded_results(caplog):
    def failed_lookup(name):
        raise RuntimeError("Wikidata offline")

    result = analyze(_document(), "m", lambda prompt, model: _answer(), failed_lookup)

    assert len(result["conflicts"]) == 1
    assert result["absent_actor"] == []
    assert "Wikidata actor lookup failed" in caplog.text


@pytest.mark.parametrize("value,precision,expected", [
    ("+2026-08-28T00:00:00Z", 11, datetime.date(2026, 8, 28)),
    ("+2026-08-00T00:00:00Z", 10, datetime.date(2026, 8, 31)),
    ("+2026-00-00T00:00:00Z", 9, datetime.date(2026, 12, 31)),
    ("+1700-00-00T00:00:00Z", 7, None),
])
def test_wikidata_date_takes_the_latest_possible_day(value, precision, expected):
    assert parse_wikidata_date(value, precision) == expected


@pytest.mark.parametrize("value", ["2026-12-20T10:00:00", "Sun, 20 Dec 2026 10:00:00 GMT"])
def test_document_date_formats(value):
    assert parse_document_date(value) == datetime.date(2026, 12, 20)
