"""Institutions shared by many countries: one entity per (institution, country), decided per mention."""

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("unidecode")

from library.country_institutions import (  # noqa: E402
    detect_institutions,
    extract_institutions,
    fold_mivd_mentions,
    parse_name,
)
from library.org_descriptors import identity_variants  # noqa: E402


def _countries(text):
    return {name: [m["form"] for m in entry["mentions"]] for name, entry in detect_institutions(text).items()}


@pytest.mark.parametrize("text,expected", [
    ("Rosyjskie MSZ wydało notę.", "Ministerstwo Spraw Zagranicznych (Rosja)"),
    ("Oświadczenie rosyjskiego MSZ-u.", "Ministerstwo Spraw Zagranicznych (Rosja)"),
    ("Komunikat MSZ Zjednoczonych Emiratów Arabskich.",
     "Ministerstwo Spraw Zagranicznych (Zjednoczone Emiraty Arabskie)"),
    ("Pisze Ministerstwo Obrony Federacji Rosyjskiej.", "Ministerstwo Obrony (Rosja)"),
    ("Według rosyjskiego resortu obrony.", "Ministerstwo Obrony (Rosja)"),
    ("Szef Departamentu Obrony USA przyleciał.", "Departament Obrony (Stany Zjednoczone)"),
    ("Doradca rządu Wielkiej Brytanii.", "Rząd (Wielka Brytania)"),
    ("Nadzoruje to brytyjski wywiad.", "Wywiad (Wielka Brytania)"),
    ("Orzekł Sąd Najwyższy Brazylii.", "Sąd Najwyższy (Brazylia)"),
    ("Tak działają rosyjskie służby specjalne.", "Służby specjalne (Rosja)"),
    ("Ujawnił to wywiad ukraiński.", "Wywiad (Ukraina)"),
    ("MSZ milczy.", "Ministerstwo Spraw Zagranicznych (kraj nieustalony)"),
])
def test_country_of_one_mention(text, expected):
    assert list(_countries(text)) == [expected]


@pytest.mark.parametrize("text", [
    "Rząd zdecyduje jutro.",  # a common noun without a country is not an organization
    "Udzielił wywiadu dla telewizji, a w wywiadzie dodał więcej.",
    "Pisze Ministerstwo Obrony Talibów.",
    "Zdecydował europejski parlament.",
])
def test_no_entity(text):
    assert _countries(text) == {}


def test_mivd_description_and_acronym_are_one_mention_in_document_11345():
    sentence = (
        "Istotną rolę mają odgrywać holenderski wywiad wojskowy MIVD oraz Dowództwo Cybernetyczne "
        "(Defensie Cyber Commando)."
    )
    text = f"{sentence} MIVD miał również wielokrotnie ostrzegać ukraińskie wojsko."
    groups = {("placeName", "MIVD"): {"count": 1, "variants": ["MIVD"]}}
    fold_mivd_mentions(groups, text)

    assert _countries(text) == {}
    assert set(groups) == {("orgName", "MIVD")}
    group = groups["orgName", "MIVD"]
    assert group["count"] == 2
    assert group["variants"] == ["MIVD", "holenderski wywiad wojskowy MIVD"]
    assert identity_variants(group) == ["MIVD"]


def test_unqualified_dutch_intelligence_is_not_assigned_to_mivd():
    text = "Holenderski wywiad opublikował raport. MIVD wydał osobny komunikat."
    groups = {("orgName", "MIVD"): {"count": 1, "variants": ["MIVD"]}}
    fold_mivd_mentions(groups, text)

    assert _countries(text) == {"Wywiad (Holandia)": ["Holenderski wywiad"]}
    assert groups["orgName", "MIVD"]["count"] == 1


def test_two_countries_stay_apart_and_bare_name_takes_the_latest_one():
    text = ("Rosyjskie Ministerstwo Obrony milczy. Ministerstwo Obrony dodało. "
            "Syryjskie Ministerstwo Obrony odpowiada. Ministerstwo Obrony potwierdza.")
    assert _countries(text) == {
        "Ministerstwo Obrony (Rosja)": ["Rosyjskie Ministerstwo Obrony", "Ministerstwo Obrony"],
        "Ministerstwo Obrony (Syria)": ["Syryjskie Ministerstwo Obrony", "Ministerstwo Obrony"],
    }


def test_context_does_not_cross_chapters_distance_or_another_qualifier():
    unknown = "Ministerstwo Obrony (kraj nieustalony)"
    assert unknown in _countries("## A\nRosyjskie Ministerstwo Obrony.\n## B\nMinisterstwo Obrony.")
    assert unknown in _countries("Rosyjskie Ministerstwo Obrony. " + "tak " * 1000 + "Ministerstwo Obrony.")
    assert unknown in _countries(
        "Rosyjskie Ministerstwo Obrony. Ministerstwo Obrony Talibów. Ministerstwo Obrony.")


@pytest.mark.parametrize("name,country", [
    ("Ministerstwo Obrony Rosji", "Rosja"),
    ("Chińskie Ministerstwo Spraw Zagranicznych", "Chiny"),
    ("Brytyjskie Ministerstwo Obrony", "Wielka Brytania"),
    ("MSZ", None),
])
def test_parse_name(name, country):
    assert parse_name(name)[1] == country


@pytest.mark.parametrize("name", [
    "Główny Zarząd Wywiadu Ministerstwa Obrony Ukrainy", "Ministerstwo Obrony Talibów", "Rząd", "Kreml",
])
def test_parse_name_rejects_other_names(name):
    assert parse_name(name) is None


def test_extract_replaces_only_whole_institution_groups():
    groups = {
        ("orgName", "Ministerstwo Obrony"): {"count": 2, "variants": ["Ministerstwo Obrony Rosji",
                                                                      "Ministerstwa Obrony"]},
        ("orgName", "MSZ"): {"count": 1, "variants": [], "manual": True},
        ("orgName", "Telegramie Ministerstwa Obrony Rosji"): {"count": 1, "variants": []},
        ("orgName", "Kreml"): {"count": 1, "variants": []},
    }
    extract_institutions(groups, "Ministerstwo Obrony Rosji. Ministerstwa Obrony. MSZ.")
    assert {key[1] for key in groups} == {"MSZ", "Telegramie Ministerstwa Obrony Rosji", "Kreml"}


def test_refresh_stores_one_row_per_country_with_quotes_and_no_link_for_unknown():
    from library.entity_service import filter_entities_to_text, refresh_document_entities
    from test_entity_service import _session_with_exclusions

    text = "Rosyjskie MSZ protestuje. Irańskie MSZ odpowiada.\n## B\nMSZ milczy."
    session = _session_with_exclusions([])

    def organization(_session, name, _entry):
        return MagicMock(id={"Rosja": 1, "Iran": 2}[name.split("(")[1][:-1]])

    with patch("library.entity_service.extract_entities",
               return_value=[{"text": "MSZ", "lemma": "MSZ", "label": "orgName"}]), \
         patch("library.country_institutions.resolve_institution_organization", side_effect=organization), \
         patch("library.entity_service.resolve_or_create") as resolve:
        rows = refresh_document_entities(session, 11321, text)

    resolve.assert_not_called()
    by_name = {row.entity_text: row for row in rows if row.entity_type == "orgName"}
    assert set(by_name) == {f"Ministerstwo Spraw Zagranicznych ({c})" for c in ("Rosja", "Iran", "kraj nieustalony")}
    assert all(row.mention_count == 0 and row.variants == [] and len(row.scoped_mentions) == 1
               for row in by_name.values())
    links = [c.args[0] for c in session.add.call_args_list if type(c.args[0]).__name__ == "DocumentOrganization"]
    assert sorted(link.organization_id for link in links) == [1, 2]

    grouped = {"orgName": [{"text": name, "variants": [], "count": 1, "scoped_mentions": row.scoped_mentions}
                           for name, row in by_name.items()]}
    first_chapter = filter_entities_to_text(grouped, "Rosyjskie MSZ protestuje. Irańskie MSZ odpowiada.\n")
    assert {item["text"]: item["chapter_variants"] for item in first_chapter["orgName"]} == {
        "Ministerstwo Spraw Zagranicznych (Rosja)": ["Rosyjskie MSZ"],
        "Ministerstwo Spraw Zagranicznych (Iran)": ["Irańskie MSZ"],
    }
