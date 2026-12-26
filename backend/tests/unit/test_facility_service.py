from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from library.facility_service import extract_facility_candidates


def _place(name: str, variants: list[str] | None = None):
    return SimpleNamespace(entity_text=name, variants=variants or [])


def test_extracts_nuclear_power_plant_from_type_and_known_place():
    candidates = extract_facility_candidates(
        "W elektrowni jądrowej Gravelines wyłączono trzy reaktory. "
        "Elektrownia jądrowa Gravelines działa na północy Francji.",
        [_place("Gravelines")],
    )

    assert len(candidates) == 1
    assert candidates[0]["canonical_name"] == "Elektrownia jądrowa Gravelines"
    assert candidates[0]["facility_type"] == "nuclear_power_plant"
    assert candidates[0]["mention_count"] == 2


def test_does_not_turn_a_bare_place_into_facility():
    assert extract_facility_candidates("Gravelines leży na północy Francji.", [_place("Gravelines")]) == []


def test_uses_canonical_place_for_inflected_surface_form():
    candidates = extract_facility_candidates(
        "W elektrowni jądrowej Gravelines doszło do awarii.",
        [_place("Gravelines", ["Gravelines"])],
    )

    assert candidates[0]["canonical_name"] == "Elektrownia jądrowa Gravelines"


def test_merges_bare_power_plant_mention_into_more_specific_nuclear_plant():
    candidates = extract_facility_candidates(
        "Elektrownia jądrowa Gravelines zatrzymała reaktory. "
        "W elektrowni Gravelines trwa przegląd.",
        [_place("Gravelines")],
    )

    assert len(candidates) == 1
    assert candidates[0]["facility_type"] == "nuclear_power_plant"
    assert candidates[0]["mention_count"] == 2


@pytest.mark.parametrize(("phrase", "kind"), [
    ("W bazie lotniczej Kleine-Brogel, położonej", "air_base"),  # document #11416
    ("W bazie lądowej Przykład", "land_base"),
    ("W bazie marynarki wojennej Przykład", "naval_base"),
    ("W bazie wojskowej Przykład", "military_base"),
])
def test_detects_grounded_named_bases(phrase, kind):
    place = _place("Kleine-Brogel" if kind == "air_base" else "Przykład")
    candidates = extract_facility_candidates(phrase, [place])
    assert [(candidate["facility_type"], candidate["mention_count"]) for candidate in candidates] == [(kind, 1)]


@pytest.mark.parametrize("text", [
    "W miejscowości Kleine-Brogel otwarto bibliotekę.",
    "W bazie lotniczej Kleine-Brogel-Wschód rozpoczęto remont.",
])
def test_rejects_unqualified_or_partial_base_name(text):
    assert extract_facility_candidates(text, [_place("Kleine-Brogel")]) == []


def test_chapter_facility_ignores_a_bare_settlement_and_counts_all_base_inflections():
    from library.entity_service import filter_entities_to_text

    grouped = {
        "facility": [{
            "text": "Baza lotnicza Kleine-Brogel", "place_kind": "air_base", "place_names": ["Kleine-Brogel"],
            "count": 3,
        }],
        "placeName": [{
            "text": "Kleine-Brogel", "count": 4, "variants": ["Kleine-Brogel"],
            "base_mentions": [{"kind": "air_base", "count": 3}],
        }],
    }
    chapter = filter_entities_to_text(
        grouped, "W bazie lotniczej Kleine-Brogel. Bazę lotniczą Kleine-Brogel opisano. Miejscowość Kleine-Brogel.",
    )
    assert chapter["facility"][0]["count"] == 2
    assert chapter["placeName"][0]["count"] == 3
    assert chapter["placeName"][0]["base_mentions"] == [{"kind": "air_base", "count": 2}]
    assert not filter_entities_to_text(grouped, "Miejscowość Kleine-Brogel.")["facility"]
