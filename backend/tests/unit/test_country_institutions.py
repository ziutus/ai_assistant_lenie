"""Institutions shared by many countries: one entity per (institution, country), decided per mention."""

import json
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("unidecode")

from library.country_institutions import (  # noqa: E402
    detect_institutions,
    extract_institutions,
    fold_mivd_mentions,
    parse_name,
    resolve_institution_organization,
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
    ("Głosował Senat Filipin.", "Senat (Filipiny)"),
    ("Uchwalił to amerykański Senat.", "Senat (Stany Zjednoczone)"),
    ("Senat Stanów Zjednoczonych odrzucił ustawę.", "Senat (Stany Zjednoczone)"),
    ("dwór królewski Norwegii", "Dwór królewski (Norwegia)"),
    ("norweski dwór królewski", "Dwór królewski (Norwegia)"),
    ("Dwór królewski Hiszpanii", "Dwór królewski (Hiszpania)"),
    ("norweska rodzina królewska", "Rodzina królewska (Norwegia)"),
    ("rodzina królewska Norwegii", "Rodzina królewska (Norwegia)"),
    ("brytyjskiej rodziny królewskiej", "Rodzina królewska (Wielka Brytania)"),
    ("Rodziny Królewskie  Norwegii", "Rodzina królewska (Norwegia)"),
])
def test_country_of_one_mention(text, expected):
    assert list(_countries(text)) == [expected]


@pytest.mark.parametrize("text", [
    "Rząd zdecyduje jutro.",  # a common noun without a country is not an organization
    "Udzielił wywiadu dla telewizji, a w wywiadzie dodał więcej.",
    "Pisze Ministerstwo Obrony Talibów.",
    "Zdecydował europejski parlament.",
    "Senat uczelni zebrał się wczoraj.",
    "Senat zdecyduje jutro.",
    "Senat Uniwersytetu Warszawskiego przyjął uchwałę.",
])
def test_no_entity(text):
    assert _countries(text) == {}


def test_royal_court_mentions_in_document_11355():
    text = (
        "Dwór królewski przedstawił inną wersję: o ochronę prywatności rodziny zabiegał ówczesny król Harald V. "
        "Po wydaniu tej opinii dwór królewski wezwał na spotkanie komendanta policji w Oslo oraz szefa norweskiej policji."
    )
    forms = ["Dwór królewski", "dwór królewski"]
    unknown = detect_institutions(text)["Dwór królewski (kraj nieustalony)"]
    assert unknown["institution"].key == "royal_court"
    assert unknown["institution"].organization_type == "state_body"
    assert unknown["country"] is None
    assert [mention["form"] for mention in unknown["mentions"]] == forms

    def resolve_unknown(_section, mentions):
        assert [mention["institution"].key for mention in mentions] == ["royal_court", "royal_court", "police"]
        return ["Norwegia", "Norwegia", None]

    resolved = detect_institutions(text, resolve_unknown=resolve_unknown)["Dwór królewski (Norwegia)"]
    assert resolved["country"] == "Norwegia"
    assert [mention["form"] for mention in resolved["mentions"]] == forms

    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(
            _verdict(1, "Norwegia"), _verdict(2, "Norwegia"), _verdict(3, "uncertain"),
        )) as ask,
    ):
        entities = extract_institutions({}, text, document_id=11355, document_type="webpage", is_private=False)
    assert entities["Dwór królewski (Norwegia)"] == {
        **resolved,
        "mentions": [{**m, "prompt_version": "ner_institution_country-builtin"} for m in resolved["mentions"]],
    }
    request = json.loads(ask.call_args.args[0].removeprefix("DANE JSON:\n"))
    assert request["countries"] == ["Norwegia"]
    assert [mention["institution"] for mention in request["mentions"]] == ["Dwór królewski", "Dwór królewski", "Policja"]
    assert [mention["named"] for mention in request["mentions"]] == [True, True, False]


def test_royal_family_mentions_in_document_11355():
    text = (
        "Raporty dotyczyły ochrony rodziny królewskiej. "
        "Mówiono o zapewnieniu ochrony rodziny królewskiej. "
        "Sprawa dotyczyła norweskiej rodziny królewskiej. "
        "Dwór królewski przedstawił inną wersję: o ochronę prywatności rodziny zabiegał ówczesny król Harald V."
    )

    def resolve_unknown(_section, mentions):
        assert [mention["institution"].key for mention in mentions] == ["royal_family", "royal_family", "royal_court"]
        return ["Norwegia"] * 3

    entities = detect_institutions(text, resolve_unknown=resolve_unknown)
    assert set(entities) == {"Rodzina królewska (Norwegia)", "Dwór królewski (Norwegia)"}
    family = entities["Rodzina królewska (Norwegia)"]
    assert family["institution"].key == "royal_family"
    assert family["institution"].organization_type == "other"
    assert family["explicit_forms"] == ["norweskiej rodziny królewskiej"]
    expected_mentions = [
        ("rodziny królewskiej", "Raporty dotyczyły ochrony rodziny królewskiej"),
        ("rodziny królewskiej", "zapewnieniu ochrony rodziny królewskiej"),
        ("norweskiej rodziny królewskiej", "Sprawa dotyczyła norweskiej rodziny królewskiej"),
    ]
    for (form, fragment), mention in zip(expected_mentions, family["mentions"], strict=True):
        assert mention["form"] == form
        assert fragment in mention["quote"]
        assert mention["quote"] in text

    court = entities["Dwór królewski (Norwegia)"]
    assert court["institution"].key == "royal_court"
    assert [mention["form"] for mention in court["mentions"]] == ["Dwór królewski"]


def test_royal_family_requires_a_resolved_country():
    bare = "Ochrona rodziny królewskiej była priorytetem."
    assert detect_institutions(bare) == {}
    resolve = MagicMock(return_value=[None])
    assert detect_institutions(bare, resolve_unknown=resolve) == {}
    resolve.assert_called_once()

    text = f"Norweska rodzina królewska wydała komunikat. {bare}"
    assert _countries(text) == {"Rodzina królewska (Norwegia)": ["Norweska rodzina królewska"]}


def test_extract_institutions_replaces_bare_royal_family_ner_group():
    name = "Rodzina królewska"
    groups = {("orgName", name): {"count": 1, "variants": [name]}}
    text = "Norweska rodzina królewska wydała komunikat. Rodzina królewska zabrała głos."
    with patch("library.country_institution_context.classify_institution_countries", return_value=["Norwegia"]):
        entities = extract_institutions(groups, text, document_type="webpage", is_private=False)

    assert groups == {}
    assert list(entities) == ["Rodzina królewska (Norwegia)"]
    assert [mention["form"] for mention in entities["Rodzina królewska (Norwegia)"]["mentions"]] == [
        "Norweska rodzina królewska", name,
    ]


@pytest.mark.parametrize("name", ["Rodzina królewska w Oslo", "Rodzina Królewska we Francji"])
def test_royal_family_leaves_a_longer_proper_name_to_ner(name):
    groups = {("orgName", name): {"count": 1, "variants": [name]}}
    text = f"Norweska rodzina królewska wydała komunikat. {name} to nazwa wystawy."
    with patch("library.country_institution_context.classify_institution_countries") as classify:
        entities = extract_institutions(groups, text, document_type="webpage", is_private=False)

    classify.assert_not_called()
    assert set(groups) == {("orgName", name)}
    assert [mention["form"] for mention in entities["Rodzina królewska (Norwegia)"]["mentions"]] == [
        "Norweska rodzina królewska",
    ]


def test_police_mentions_in_document_11355():
    text = (
        "Według ustaleń policja usunęła raporty. "
        "Na spotkanie wezwano komendanta policji w Oslo oraz szefa norweskiej policji. "
        "Jak ustaliła NRK, policja początkowo zamierzała zachować raporty z 2016 r. "
        "To ustalenia norweskiej policji."
    )

    def resolve_unknown(_section, mentions):
        assert [mention["institution"].key for mention in mentions] == ["police"] * 3
        return ["Norwegia"] * 3

    entities = detect_institutions(text, resolve_unknown=resolve_unknown)
    assert set(entities) == {"Policja (Norwegia)"}
    entry = entities["Policja (Norwegia)"]
    assert entry["explicit_forms"] == ["norweskiej policji"]
    expected_mentions = [
        ("policja", "policja usunęła raporty"),
        ("policji", "komendanta policji w Oslo"),
        ("norweskiej policji", "szefa norweskiej policji"),
        ("policja", "policja początkowo zamierzała"),
        ("norweskiej policji", "ustalenia norweskiej policji"),
    ]
    for (form, fragment), mention in zip(expected_mentions, entry["mentions"], strict=True):
        assert mention["form"] == form
        assert fragment in mention["quote"]
        assert mention["quote"] in text


@pytest.mark.parametrize("text", [
    "Norwegia. Policja wydała komunikat.",
    "Norwegia i Polska. Norweska policja wydała komunikat. Policja rozpoczęła śledztwo.",
])
def test_unresolved_common_nouns_are_ignored(text):
    resolve = MagicMock(return_value=[None])
    assert detect_institutions(text, resolve_unknown=resolve) == detect_institutions(text)
    resolve.assert_called_once()


def test_common_noun_candidate_limit_is_per_chapter():
    body = "Europejski parlament obraduje. Norweska policja milczy. " + "Policja odpowiada. " * 41
    text = f"## Pierwszy\n{body}MSZ milczy.\n## Drugi\n{body}"

    def resolve_unknown(_section, mentions):
        return ["Norwegia"] * len(mentions)

    resolve = MagicMock(side_effect=resolve_unknown)
    entities = detect_institutions(text, resolve_unknown=resolve)

    candidate_keys = [
        [mention["institution"].key for mention in call.args[1]]
        for call in resolve.call_args_list
    ]
    assert candidate_keys == [["police"] * 40 + ["foreign"], ["police"] * 40]
    assert len(entities["Policja (Norwegia)"]["mentions"]) == 82


def test_royal_courts_stay_separate_and_bare_forms_inherit_the_country():
    text = (
        "Norweski dwór królewski wydał komunikat. Oświadczenie dworu królewskiego. "
        "Hiszpański dwór królewski odpowiedział. Mówiono o dworze królewskim."
    )
    assert _countries(text) == {
        "Dwór królewski (Norwegia)": ["Norweski dwór królewski", "dworu królewskiego"],
        "Dwór królewski (Hiszpania)": ["Hiszpański dwór królewski", "dworze królewskim"],
    }


def test_royal_court_leaves_a_longer_proper_name_to_ner():
    name = "Dwór Królewski w Warszawie"
    groups = {("orgName", name): {"count": 1, "variants": [name]}}
    text = f"Polska. Dwór królewski Norwegii wydał komunikat. {name} otwarto dla zwiedzających."
    with patch("library.country_institution_context.classify_institution_countries") as classify:
        entities = extract_institutions(groups, text, document_type="webpage", is_private=False)

    classify.assert_not_called()
    assert parse_name(name) is None
    assert ("orgName", name) in groups
    assert list(entities) == ["Dwór królewski (Norwegia)"]
    assert [mention["form"] for mention in entities["Dwór królewski (Norwegia)"]["mentions"]] == [
        "Dwór królewski Norwegii",
    ]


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
    ("Dwór królewski", None),
    ("hiszpański dwór królewski", "Hiszpania"),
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


def _verdict(number, country, confidence="high"):
    return {"number": number, "country": country, "confidence": confidence, "rationale": "Kontekst instytucji"}


def _response(*verdicts):
    return MagicMock(response_text=json.dumps({"mentions": verdicts}))


def test_document_11342_chapter_9_resolves_us_departments_individually():
    text = (
        "## Zarzuty dla funkcjonariusza ICE\n"
        "Departament Bezpieczeństwa Krajowego określił postawione zarzuty mianem politycznie motywowanego odwetu. "
        "W oświadczeniu stwierdzono, że nieudana polityka miast azylowych w Minnesocie stworzyła warunki. "
        "Pod koniec 2025 roku w ramach operacji Metro Search administracja skierowała do Minneapolis ponad "
        "3000 funkcjonariuszy Departamentu Bezpieczeństwa Krajowego. "
        "Co więcej, Departament Sprawiedliwości przekazał, że kontynuuje dochodzenie w sprawie śmierci Pretiego. "
        "Todd Blanche, pełniący wówczas funkcję zastępcy prokuratora generalnego USA, poinformował w styczniu, "
        "że resort wszczął dochodzenie."
    )
    groups = {("orgName", "Departament Sprawiedliwości"): {"count": 1, "variants": []}}
    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(*[
            _verdict(number, "Stany Zjednoczone") for number in range(1, 4)
        ])) as ask,
    ):
        entities = extract_institutions(groups, text, document_id=11342, document_type="youtube", is_private=False)
    assert groups == {}
    assert set(entities) == {
        "Departament Bezpieczeństwa Krajowego (Stany Zjednoczone)",
        "Departament Sprawiedliwości (Stany Zjednoczone)",
    }
    assert [len(entry["mentions"]) for entry in entities.values()] == [2, 1]
    assert all(not entry["explicit_forms"] for entry in entities.values())
    request = json.loads(ask.call_args.args[0].removeprefix("DANE JSON:\n"))
    assert request["countries"] == ["Stany Zjednoczone"]
    assert "[[Departament Sprawiedliwości]]" in request["mentions"][2]["context"]
    assert "prokuratora generalnego USA" in request["mentions"][2]["context"]
    assert ask.call_args.kwargs["document_id"] == 11342


@pytest.mark.parametrize("country,confidence", [("uncertain", "high"), ("Polska", "medium"), ("Kanada", "high")])
def test_context_does_not_force_single_candidate_or_allow_other_countries(country, confidence):
    text = "Polska została wspomniana. Ministerstwo Obrony wydało komunikat."
    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(_verdict(1, country, confidence))),
    ):
        entities = extract_institutions({}, text, document_type="youtube", is_private=False)
    assert list(entities) == ["Ministerstwo Obrony (kraj nieustalony)"]


def test_context_is_chapter_local_and_explicit_country_wins():
    text = "## A\nUSA. Ministerstwo Obrony Rosji.\n## B\nPolska. Ministerstwo Obrony wydało komunikat."
    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(_verdict(1, "Polska"))) as ask,
    ):
        entities = extract_institutions({}, text, document_type="youtube", is_private=False)
    assert set(entities) == {"Ministerstwo Obrony (Rosja)", "Ministerstwo Obrony (Polska)"}
    request = json.loads(ask.call_args.args[0].removeprefix("DANE JSON:\n"))
    assert request["countries"] == ["Polska"]
    ask.assert_called_once()


@pytest.mark.parametrize("document_type,is_private", [("youtube", True), ("obsidian_note", False)])
def test_private_content_never_sent_to_country_classifier(document_type, is_private):
    with patch("library.ai.ai_ask") as ask:
        entities = extract_institutions({}, "USA. Departament Sprawiedliwości wydał komunikat. Policja milczy.",
                                        document_type=document_type, is_private=is_private)
    ask.assert_not_called()
    assert list(entities) == ["Departament Sprawiedliwości (kraj nieustalony)"]


def test_incomplete_batch_preserves_unknown_mentions():
    text = "USA. Departament Sprawiedliwości wydał komunikat. Departament Bezpieczeństwa Krajowego milczy."
    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(_verdict(1, "Stany Zjednoczone"))),
    ):
        entities = extract_institutions({}, text, document_type="youtube", is_private=False)
    assert len(entities) == 2
    assert all(entry["country"] is None for entry in entities.values())


def test_same_institution_different_countries_keeps_separate_scoped_mentions():
    text = "Polska i Rosja. Ministerstwo Obrony wydało komunikat. Ministerstwo Obrony zaprotestowało."
    with (
        patch("library.country_institution_context.load_config", return_value={}),
        patch("library.ai.ai_ask", return_value=_response(_verdict(2, "Rosja"), _verdict(1, "Polska"))),
    ):
        entities = extract_institutions({}, text, document_type="youtube", is_private=False)
    assert set(entities) == {"Ministerstwo Obrony (Polska)", "Ministerstwo Obrony (Rosja)"}
    assert "wydało komunikat" in entities["Ministerstwo Obrony (Polska)"]["mentions"][0]["quote"]
    assert "zaprotestowało" in entities["Ministerstwo Obrony (Rosja)"]["mentions"][0]["quote"]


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


@pytest.mark.parametrize("phrase", [
    "Brytyjska policja antyterrorystyczna", "brytyjską policję antyterrorystyczną",
    "brytyjskiej antyterrorystycznej policji", "Policja antyterrorystyczna Wielkiej Brytanii",
])
def test_antiterrorist_police_is_not_counted_as_police(phrase):
    entities = detect_institutions(f"Sprawę bada {phrase}.")
    assert set(entities) == {"Policja antyterrorystyczna (Wielka Brytania)"}
    assert len(entities["Policja antyterrorystyczna (Wielka Brytania)"]["mentions"]) == 1


def test_antiterrorist_police_and_police_are_separate_and_bare_ner_group_is_removed():
    groups = {("orgName", "policja antyterrorystyczna"): {"count": 1, "variants": ["policja antyterrorystyczna"]}}
    text = "Brytyjska policja antyterrorystyczna weszła. Policja antyterrorystyczna milczy. Brytyjska policja też."
    entities = extract_institutions(groups, text)
    assert set(entities) == {"Policja antyterrorystyczna (Wielka Brytania)", "Policja (Wielka Brytania)"}
    assert len(entities["Policja (Wielka Brytania)"]["mentions"]) == 1
    assert groups == {}


@pytest.mark.parametrize("existing", [False, True])
def test_new_antiterrorist_police_becomes_part_of_the_police(existing):
    name = "Policja antyterrorystyczna (Wielka Brytania)"
    entry = detect_institutions("Brytyjska policja antyterrorystyczna.")[name]
    police = MagicMock(id=2875)

    def alias(_session, requested):
        return police if requested == "Policja (Wielka Brytania)" else (MagicMock(id=5) if existing else None)

    session = MagicMock()
    session.add.side_effect = lambda row: setattr(row, "id", 9)
    with patch("library.organization_registry.resolve_alias", side_effect=alias), \
         patch("library.entity_relations_service.manual_create") as relate:
        resolve_institution_organization(session, name, entry)

    if existing:
        relate.assert_not_called()
    else:
        relate.assert_called_once_with(session, {"type": "organization", "id": 9}, "czesc_organizacji",
                                       {"type": "organization", "id": 2875})
