"""Recover gazetteer names split or truncated by the NER service."""

from unittest.mock import Mock

import pytest

from library import ner_client, ner_gazetteer_store


@pytest.fixture(autouse=True)
def gazetteer(monkeypatch):
    entries = [
        ner_gazetteer_store.GazetteerEntry("city", "Saksonia-Anhalt", ("sakson* anhalt*",)),
        ner_gazetteer_store.GazetteerEntry("city", "Nowa Saksonia-Anhalt", ("nowa sakson* anhalt*",)),
    ]
    monkeypatch.setattr(ner_gazetteer_store, "_fetch_rows", lambda: entries)
    ner_gazetteer_store.invalidate_cache()


def span(text, surface, label="placeName", lemma=None):
    start = text.index(surface)
    return {"text": surface, "lemma": lemma or surface, "label": label,
            "start": start, "end": start + len(surface)}


def extract(monkeypatch, text, raw):
    response = Mock()
    response.json.return_value = {"entities": raw}
    monkeypatch.setattr(ner_client.requests, "post", Mock(return_value=response))
    monkeypatch.setattr(ner_client, "_service_url", lambda: "http://ner:8090")
    return ner_client.extract_entities(text)


@pytest.mark.parametrize("text,surface,parts", [
    ("AfD idzie po władzę w Saksonii Anhalt.", "Saksonii Anhalt", ["Saksonii", "Anhalt"]),
    ("czekamy na wybory w Saksonii Anhalt", "Saksonii Anhalt", ["Saksonii", "Anhalt"]),
    ("CDU rządząca w Saksonii-Anhalt od 2002 roku", "Saksonii-Anhalt", ["Saksonii"]),
    ("zwycięstwie w Saksonii-Anhalt AfD ogłosiła głosowanie", "Saksonii-Anhalt", ["Saksonii"]),
    ("w Saksonii\u00a0Anhalt", "Saksonii\u00a0Anhalt", ["Anhalt"]),
])
def test_recovers_full_surface(monkeypatch, text, surface, parts):
    result = extract(monkeypatch, text, [span(text, part) for part in parts])
    assert result == [span(text, surface, lemma="Saksonia-Anhalt")]


def test_occurrences_aggregate_with_written_variants(monkeypatch):
    text = "Saksonii Anhalt oraz Saksonii-Anhalt"
    raw = [span(text, "Saksonii"), span(text, "Anhalt"),
           {**span(text, "Saksonii"), "start": text.rindex("Saksonii"),
            "end": text.rindex("Saksonii") + len("Saksonii"), "label": "geogName"}]
    result = extract(monkeypatch, text, raw)
    groups = ner_client.aggregate_entities_detailed(result)
    assert len(groups) == 1
    (label, name), group = next(iter(groups.items()))
    assert label in ner_client.PLACE_TYPES
    assert name.casefold() == "saksonia-anhalt"
    assert group["count"] == 2
    assert group["variants"] == ["Saksonii Anhalt", "Saksonii-Anhalt"]


@pytest.mark.parametrize("text,parts", [
    ("Saksonia oraz Anhalt", ["Saksonia", "Anhalt"]),
    ("Saksonii, Anhalt", ["Saksonii", "Anhalt"]),
    ("Saksonii\nAnhalt", ["Saksonii", "Anhalt"]),
    ("Saksonii  Anhalt", ["Saksonii", "Anhalt"]),
    ("Karolina Północna", ["Karolina Północna"]),
])
def test_unchanged_spans(monkeypatch, text, parts):
    raw = [span(text, part) for part in parts]
    assert extract(monkeypatch, text, raw) == raw


def test_enclosing_organization_survives_and_contained_spans_are_dropped(monkeypatch):
    text = "Rada Saksonii Anhalt"
    organization = span(text, text, "orgName")
    raw = [organization, span(text, "Anhalt", "orgName"), span(text, "Saksonii")]
    assert extract(monkeypatch, text, raw) == [
        organization, span(text, "Saksonii Anhalt", lemma="Saksonia-Anhalt"),
    ]


def test_longest_fragment_wins(monkeypatch):
    text = "Nowa Saksonii Anhalt"
    raw = [span(text, "Saksonii"), span(text, "Anhalt")]
    assert extract(monkeypatch, text, raw) == [span(text, text, lemma="Nowa Saksonia-Anhalt")]


def test_window_relative_offsets(monkeypatch):
    text = "w Saksonii-Anhalt"
    monkeypatch.setattr(ner_client, "_iter_windows", lambda _: iter([text, text]))
    result = extract(monkeypatch, text * 2, [span(text, "Saksonii")])
    assert result == [span(text, "Saksonii-Anhalt", lemma="Saksonia-Anhalt")] * 2


@pytest.mark.parametrize("padding_words", [300, 600])
@pytest.mark.parametrize("place_count", [1, 3])
def test_long_transcript_has_bounded_city_lookups(monkeypatch, padding_words, place_count):
    padding = "słowo " * padding_words
    section = padding + "Nowa Saksonii Anhalt " + padding
    text = section * place_count
    raw = []
    expected = []
    for occurrence in range(place_count):
        offset = occurrence * len(section)
        for target, surface, lemma in (
            (raw, "Saksonii", "Saksonii"),
            (expected, "Nowa Saksonii Anhalt", "Nowa Saksonia-Anhalt"),
        ):
            entity = span(section, surface, lemma=lemma)
            target.append({**entity, "start": entity["start"] + offset, "end": entity["end"] + offset})

    canonical = ner_client.canonical_city_name
    calls = 0

    def bounded_lookup(surface):
        nonlocal calls
        calls += 1
        # Fail fast on the old quadratic implementation, independent of timing.
        assert calls <= 15 * place_count
        return canonical(surface)

    monkeypatch.setattr(ner_client, "canonical_city_name", bounded_lookup)
    assert extract(monkeypatch, text, raw) == expected
    assert 0 < calls <= 15 * place_count
