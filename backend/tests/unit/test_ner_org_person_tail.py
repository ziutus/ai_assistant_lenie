"""Regression coverage for person names attached to organization spans."""

from unittest.mock import Mock

import pytest

from library import ner_client

SENTENCE = (
    "Przewodniczący jemeńskiej Rady Przywództwa Prezydenckiego Rashad Al-Alimi "
    "przedstawił te postulaty podczas rozmów z Timem Hoperem, ..."
)
HEAD = "Rady Przywództwa Prezydenckiego"
HEAD_LEMMA = "Rada Przywództwa Prezydenckiego"
PERSON = "Rashad Al-Alimi"
GLUED = f"{HEAD} {PERSON}"
EVIDENCE_WINDOW = "No więc co Al-Alimi uzgodnił ... Biuro Al-Alimiego podało ..."


def _span(window, text, label, lemma=None):
    start = window.index(text)
    return {
        "text": text, "lemma": lemma if lemma is not None else text, "label": label,
        "start": start, "end": start + len(text), "pos": "PROPN", "morph": "Number=Sing",
    }


@pytest.fixture
def raw_spans():
    org = _span(SENTENCE, GLUED, "orgName", f"{HEAD_LEMMA} {PERSON}")
    standalone = [
        _span(EVIDENCE_WINDOW, "Al-Alimi", "persName"),
        _span(EVIDENCE_WINDOW, "Al-Alimiego", "persName", "Al-Alimi"),
    ]
    return org, standalone


def test_splits_org_person_tail(raw_spans):
    org, standalone = raw_spans
    head, person = ner_client._split_org_person_tail([org], SENTENCE, standalone)

    assert (head["label"], head["text"], head["lemma"]) == ("orgName", HEAD, HEAD_LEMMA)
    assert (person["label"], person["text"], person["lemma"]) == ("persName", PERSON, PERSON)
    assert head["start"] == org["start"]
    assert person["end"] == org["end"]
    for span in (head, person):
        assert SENTENCE[span["start"]:span["end"]] == span["text"]
        assert {"pos", "morph", "tokens"}.isdisjoint(span)


@pytest.mark.parametrize(
    "surface",
    [
        "Rada Bezpieczeństwa ONZ",
        "Ministerstwo Obrony Narodowej Polski",
        "Rada Obrony Narodowej ONZ",
        "Rada Obrony narodowej Al-Alimi",
    ],
)
def test_preserves_other_organizations(surface, raw_spans):
    _, standalone = raw_spans
    org = _span(surface, surface, "orgName")
    acronym = _span("ONZ", "ONZ", "persName")
    assert ner_client._split_org_person_tail([org], surface, [*standalone, acronym]) == [org]


def test_requires_standalone_evidence(raw_spans):
    org, _ = raw_spans
    assert ner_client._split_org_person_tail([org], SENTENCE, []) == [org]


@pytest.mark.parametrize("offsets", [{"start": None}, {"end": None}, {"start": 0}])
def test_requires_verified_offsets(offsets, raw_spans):
    org, standalone = raw_spans
    org.update(offsets)
    assert ner_client._split_org_person_tail([org], SENTENCE, standalone) == [org]


@pytest.mark.parametrize(
    ("span_lemma", "evidence_text", "evidence_lemma", "expected_head_lemma", "expected_person_lemma"),
    [
        (f"{HEAD_LEMMA} Rashad Łimi", "Limi", "Inne", HEAD_LEMMA, "Rashad Łimi"),
        ("Rada", "Inne", "al-alimiego", HEAD, PERSON),
    ],
)
def test_matches_normalized_surface_or_lemma(
    span_lemma, evidence_text, evidence_lemma, expected_head_lemma, expected_person_lemma, raw_spans,
):
    org, _ = raw_spans
    org["lemma"] = span_lemma
    evidence = _span(evidence_text, evidence_text, "persName", evidence_lemma)
    head, person = ner_client._split_org_person_tail([org], SENTENCE, [evidence])
    assert head["lemma"] == expected_head_lemma
    assert person["lemma"] == expected_person_lemma


def test_extract_and_aggregate_split_groups(monkeypatch, raw_spans):
    org, standalone = raw_spans
    first = Mock()
    first.json.return_value = {"entities": [org]}
    second = Mock()
    second.json.return_value = {"entities": standalone}
    monkeypatch.setattr(ner_client, "_iter_windows", lambda _: iter((SENTENCE, EVIDENCE_WINDOW)))
    monkeypatch.setattr(ner_client, "_service_url", lambda: "http://ner:8090")
    monkeypatch.setattr(ner_client.requests, "post", Mock(side_effect=[first, second]))

    groups = ner_client.aggregate_entities_detailed(ner_client.extract_entities(f"{SENTENCE} {EVIDENCE_WINDOW}"))

    assert groups["orgName", HEAD_LEMMA]["variants"] == [HEAD]
    assert groups["persName", PERSON]["variants"] == [PERSON]
    assert all(GLUED not in group["variants"] for group in groups.values())
