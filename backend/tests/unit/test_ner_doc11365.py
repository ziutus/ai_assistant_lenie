"""Regressions from document #11365, each with a counterexample that must stay unchanged."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library import organization_registry
from library.city_gazetteer import canonical_city_name
from library.country_gazetteer import canonical_country_name, count_country_mentions
from library.country_institutions import detect_institutions, extract_institutions
from library.entity_service import _fold_registry_places_into_orgs, filter_entities_to_text
from library.media_heads import add_media_head_variants
from library.named_event_detector import detect_named_events
from library.ner_client import _complete_ds_names, _join_patron_names, aggregate_entities_detailed
from library.org_nominative import is_candidate, propose_nominative, stems_match
from library.organization_mention_gazetteer import detect_western_states
from library.slogan_countries import detect_slogan_countries


@pytest.mark.parametrize("original,nominative", [
    ("Koronnej Służby Prokuratorskiej", "Koronna Służba Prokuratorska"),
    ("Azjatyckiego Forum Współpracy Gospodarczej", "Azjatyckie Forum Współpracy Gospodarczej"),
    ("Białym Domu", "Biały Dom"),
    ("Radzie Bezpieczeństwa Narodowego", "Rada Bezpieczeństwa Narodowego"),
    ("Dworu Królewskiego", "Dwór Królewski"),
])
def test_inflections_of_the_same_words_are_accepted(original, nominative):
    assert stems_match(original, nominative)


@pytest.mark.parametrize("original,proposed", [
    ("Białym Domu", "White House"),
    ("Koronnej Służby Prokuratorskiej", "Koronna Prokuratura"),
    ("Koronnej Służby Prokuratorskiej", "Koronna Służba Policyjna"),
    ("Sojuszu ds. Chin", "Sojusz do Chin"),
    ("Rady UE", "Rada Ue"),
    ("Banku Anglii", "bank Anglii"),
])
def test_other_words_are_rejected(original, proposed):
    assert not stems_match(original, proposed)


def test_only_whole_multiword_names_are_asked_about():
    assert not is_candidate("Kremlu")
    assert not is_candidate("Międzyparlamentarnym Sojuszu ds.")


@pytest.mark.parametrize("answer,expected", [
    ("Koronna Służba Prokuratorska", "Koronna Służba Prokuratorska"),
    (' „Koronna Służba Prokuratorska”.\nDodatkowe zdanie', "Koronna Służba Prokuratorska"),
    (": Koronnej Służby Prokuratorskiej", None),
    ("Crown Prosecution Service", None),
    ("nie wiem", None),
    ("", None),
])
def test_model_answer_is_never_trusted(answer, expected):
    evidence: dict = {}
    with patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text=answer)) as ask, \
            patch("library.org_nominative.load_config", return_value={}), \
            patch("library.org_nominative.load_active_prompt",
                  side_effect=lambda task, variant: __import__("library.prompt_templates", fromlist=["x"])
                  .builtin(task, variant)):
        result = propose_nominative("Koronnej Służby Prokuratorskiej", document_id=1, evidence=evidence)
    assert result == expected
    assert ask.call_args.args[0] == "Koronnej Służby Prokuratorskiej =>"
    assert "response_format" not in ask.call_args.kwargs
    assert evidence.get("prompt_version") == ("ner_org_nominative-builtin" if expected else None)


@pytest.mark.parametrize("original,answer", [
    ("Alexandrem Stubbem", "Alexander Stubb"),
    ("Wołodymyra Zełenskiego", "Wołodymyr Zełenski"),
    ("Henry’ego Kissingera", "Henry Kissinger"),
])
def test_person_nominatives_of_doc_11443_pass_the_check(original, answer):
    assert stems_match(original, answer)


def _empty_session():
    session = MagicMock()
    session.execute.return_value.scalars.return_value.first.return_value = None
    session.execute.return_value.scalars.return_value.all.return_value = []
    return session


def test_new_organization_takes_the_nominative_and_keeps_the_surface_as_alias():
    session = _empty_session()
    organization, _ = organization_registry.resolve_or_create(
        session, "Koronnej Służby Prokuratorskiej", [],
        nominative=lambda _name: "Koronna Służba Prokuratorska",
    )
    assert organization.canonical_name == "Koronna Służba Prokuratorska"
    aliases = [call.args[0].alias for call in session.add.call_args_list
               if type(call.args[0]).__name__ == "OrganizationAlias"]
    assert aliases == ["Koronnej Służby Prokuratorskiej"]


def test_nominative_is_not_asked_for_a_known_organization():
    nominative = MagicMock()
    with patch.object(organization_registry, "resolve_alias", return_value=MagicMock(canonical_name="Biały Dom", id=1)):
        organization_registry.resolve_or_create(_empty_session(), "Białym Domu", [], nominative=nominative)
    nominative.assert_not_called()


def test_aggregate_marks_only_organizations_without_a_nominative():
    inflected = {"text": "Koronnej Służby Prokuratorskiej", "label": "orgName", "morph": "Case=Gen",
                 "lemma": "Koronny służba prokuratorski", "pos": "NOUN"}
    nominative = {"text": "Koronna Służba Prokuratorska", "label": "orgName", "morph": "Case=Nom",
                  "lemma": "Koronny służba prokuratorski", "pos": "NOUN"}
    assert next(iter(aggregate_entities_detailed([inflected]).values()))["inflected_only"] is True
    assert all("inflected_only" not in group
               for group in aggregate_entities_detailed([inflected, nominative]).values())


def _raw(window, text, label, morph="", lemma=None):
    start = window.index(text)
    return {"text": text, "label": label, "morph": morph, "lemma": lemma or text,
            "start": start, "end": start + len(text), "pos": "PROPN"}


def test_library_with_its_patron_is_one_organization():
    window = "Demonstracja przed Biblioteką Ronalda Reagana w Kalifornii."
    joined = _join_patron_names([
        _raw(window, "Biblioteką", "orgName", "Case=Ins"),
        _raw(window, "Ronalda Reagana", "persName", "Case=Gen", "Ronald Reagan"),
    ], window)
    groups = aggregate_entities_detailed(joined)
    assert list(groups) == [("orgName", "Biblioteka Ronalda Reagana")]
    assert groups["orgName", "Biblioteka Ronalda Reagana"]["variants"] == ["Biblioteką Ronalda Reagana"]


@pytest.mark.parametrize("window,person,morph", [
    ("W Bibliotece Ronald Reagan powiedział, że to koniec.", "Ronald Reagan", "Case=Nom"),
    ("w bibliotece Jana Kowalskiego leżała książka", "Jana Kowalskiego", "Case=Gen"),
    ("Biblioteka, zdaniem Jana Kowalskiego, jest zamknięta.", "Jana Kowalskiego", "Case=Gen"),
])
def test_a_person_near_a_library_stays_a_person(window, person, morph):
    raw = [_raw(window, person, "persName", morph)]
    assert _join_patron_names(raw, window) == raw


@pytest.mark.parametrize("text,count", [
    ("ingerowanie w sprawy krajów zachodnich.", 1),
    ("Państwa zachodnie i kraje zachodnie milczą, a państwom zachodnim to na rękę.", 3),
    ("kraje zachodniej Afryki", 0),
    ("zachodnioafrykańskie państwa", 0),
    ("kraje zachodnioeuropejskie", 0),
])
def test_western_states(text, count):
    assert sum(detect_western_states(text).values()) == count


def test_countries_inside_capital_slogans():
    text = 'hasła "NIE POZWÓL, BY TAJWAN STAŁ SIĘ UKRAINĄ" oraz "DBAJCIE NAJPIERW O AMERYKĘ".'
    found = detect_slogan_countries(text, [])
    assert {country: list(forms) for country, forms in found.items()} == {
        "Tajwan": ["TAJWAN"], "Ukraina": ["UKRAINĄ"], "Stany Zjednoczone": ["AMERYKĘ"],
    }


def test_slogan_countries_are_not_counted_twice_and_the_rule_stays_narrow():
    assert detect_slogan_countries("BY TAJWAN STAŁ SIĘ WOLNY", [{"text": "TAJWAN", "label": "placeName"}]) == {}
    assert detect_slogan_countries("KOCHAMY AMERYKĘ POŁUDNIOWĄ BARDZO", []) == {}
    assert detect_slogan_countries("Kochamy Amerykę i Ukrainę bardzo.", []) == {}
    assert detect_slogan_countries("Spór USA i Ukrainy.", []) == {}


MBP = "Ministerstwem Bezpieczeństwa Państwowego w Pekinie"


def test_institution_inside_a_longer_organization_name_is_not_counted():
    text = f"Obywatel Chin współpracował z {MBP}."
    assert detect_institutions(text, organization_names=[MBP]) == {}
    groups = {("orgName", MBP): {"count": 1, "variants": []}}
    assert extract_institutions(groups, text) == {}
    assert ("orgName", MBP) in groups


@pytest.mark.parametrize("name", [
    "Ministerstwa Spraw Wewnętrznych Wielkiej Brytanii",
    "Ministerstwa Spraw Zagranicznych i Ministerstwa Obrony",
])
def test_institution_names_and_lists_are_still_counted(name):
    assert detect_institutions(f"Rzecznik {name} milczy.", organization_names=[name])


def test_the_same_institution_outside_the_longer_name_is_still_counted():
    text = f"Współpracował z {MBP}. Potem chińskie Ministerstwo Bezpieczeństwa milczało."
    found = detect_institutions(text, organization_names=[MBP])
    assert [len(entry["mentions"]) for entry in found.values()] == [1]


@pytest.mark.parametrize("text,name", [
    ("na szczycie Azjatyckiego Forum Współpracy Gospodarczej (APEC), który", "szczyt APEC"),
    ("przed szczytem NATO w Hadze", "szczyt NATO"),
    ("Szczyt G20 się zakończył", "szczyt G20"),
])
def test_summits_of_listed_organizers(text, name):
    assert list(detect_named_events(text)) == [name]


@pytest.mark.parametrize("text", [
    "na szczycie góry", "szczyt kariery", "szczyt Unii Europejskiej", "na szczycie, jak podaje NATO",
    "szczyt formy. Rozmawiali o Forum (APEC)", "szczytowy punkt NATO",
])
def test_other_summits_are_ignored(text):
    assert detect_named_events(text) == {}


@pytest.mark.parametrize("sentence,surface", [
    ('Gazecie "The Telegraph" nie udało się.', 'Gazecie "The Telegraph"'),
    ("Jak pisze gazeta The Telegraph, to koniec.", "gazeta The Telegraph"),
    ("Dla dziennika „The Telegraph” to sukces.", "dziennika „The Telegraph”"),
])
def test_generic_word_is_part_of_the_highlighted_media_mention(sentence, surface):
    groups = {("orgName", "The Telegraph"): {"count": 1, "variants": []}}
    add_media_head_variants(groups, sentence)
    assert groups["orgName", "The Telegraph"] == {"count": 1, "variants": [surface]}
    item = {"text": "The Telegraph", "variants": [surface], "count": 1}
    chapter = filter_entities_to_text({"orgName": [item]}, sentence)["orgName"][0]
    assert (chapter["count"], chapter["chapter_variants"]) == (1, [surface])


@pytest.mark.parametrize("sentence", [
    "Widział to w telewizji, CNN podała to samo.", "Kupił gazetę. CNN milczy.", "gazeta codzienna CNN",
])
def test_generic_word_not_referring_to_the_name_is_left_out(sentence):
    groups = {("orgName", "CNN"): {"count": 1, "variants": []}}
    add_media_head_variants(groups, sentence)
    assert groups["orgName", "CNN"]["variants"] == []


@pytest.mark.parametrize("surface,city", [("Londynie", "Londyn"), ("Londynem", "Londyn"), ("Belgradzie", "Belgrad")])
def test_inflected_capitals_resolve_from_the_gazetteer(surface, city):
    assert canonical_city_name(surface) == city


@pytest.mark.parametrize("surface", ["Londyńska", "Londyńczyk", "Belgradzki", "London"])
def test_words_derived_from_capitals_are_not_the_city(surface):
    assert canonical_city_name(surface) is None


@pytest.mark.parametrize("name", [
    "Chińskiej Republiki Ludowej", "Chińska Republika Ludowa", "Chińskiej Republice Ludowej",
    "Republiki Ludowej Chin", "ChRL",
])
def test_full_name_of_china(name):
    assert canonical_country_name(name) == "Chiny"


def test_republic_of_china_is_not_the_full_name_and_mentions_count_once():
    assert canonical_country_name("Republika Chińska") is None
    assert [(entry.name_pl, count) for entry, count in count_country_mentions("Chińskiej Republiki Ludowej")] \
        == [("Chiny", 1)]


def _place(surface, lemma, morph):
    return {"text": surface, "lemma": lemma, "label": "placeName", "morph": morph, "pos": "PROPN"}


def test_masculine_locative_keeps_the_whole_lemma():
    groups = aggregate_entities_detailed([_place("Durhamie", "Durham", "Case=Loc|Gender=Masc")])
    assert list(groups) == [("placeName", "Durham")]


@pytest.mark.parametrize("surface,lemma,morph", [
    ("Wilnie", "Wiln", "Case=Loc|Gender=Masc"),
    ("Gnieźnie", "Gnieźn", "Case=Loc|Gender=Masc"),
    ("Brnem", "Brn", "Case=Ins|Gender=Neut"),
    ("Durhamie", "Durham", "Case=Loc|Gender=Neut"),
])
def test_cut_lemmas_are_still_replaced_by_the_surface(surface, lemma, morph):
    assert list(aggregate_entities_detailed([_place(surface, lemma, morph)])) == [("placeName", surface)]


@pytest.mark.parametrize("sentence,cut,full", [
    ("Posłom w Międzyparlamentarnym Sojuszu ds. Chin (IPAC) dano akta.", "Międzyparlamentarnym Sojuszu ds.",
     "Międzyparlamentarnym Sojuszu ds. Chin"),
    ("Pracuje w Agencji ds. bezpieczeństwa narodowego od lat.", "Agencji ds.", "Agencji ds. bezpieczeństwa narodowego"),
    ("Raport Biura ds. Praw Człowieka jest znany.", "Biura ds.", "Biura ds. Praw Człowieka"),
])
def test_name_cut_at_ds_takes_its_object(sentence, cut, full):
    start = sentence.index(cut)
    org = {"text": cut, "label": "orgName", "lemma": cut, "start": start, "end": start + len(cut)}
    inner = sentence.index(full) + len(cut) + 1
    other = {"text": "Chin", "label": "placeName", "lemma": "Chiny", "start": inner, "end": inner + 4}
    assert [(e["text"], e["lemma"], e["label"]) for e in _complete_ds_names([org, other], sentence)] \
        == [(full, full, "orgName")]


@pytest.mark.parametrize("text,label", [("Szef ds. Chin milczy.", "persName"), ("Komisja ds. (pilne) obraduje.", "orgName")])
def test_ds_without_a_cut_organization_is_left_alone(text, label):
    end = text.index("ds.") + 3
    entity = {"text": text[:end], "label": label, "start": 0, "end": end}
    assert _complete_ds_names([entity], text) == [entity]


def test_full_name_read_as_a_place_joins_the_registry_organization():
    full = "Azjatyckiego Forum Współpracy Gospodarczej"
    groups = {
        ("orgName", "APEC"): {"count": 1, "variants": []},
        ("geogName", full): {"count": 1, "variants": [full]},
        ("geogName", "Morze Południowochińskie"): {"count": 1, "variants": []},
    }
    known = {"APEC": SimpleNamespace(id=1261), full: SimpleNamespace(id=1261)}
    with patch("library.organization_registry.resolve_alias", side_effect=lambda _s, name: known.get(name)):
        _fold_registry_places_into_orgs(MagicMock(), groups)
    assert set(groups) == {("orgName", "APEC"), ("geogName", "Morze Południowochińskie")}
    assert groups["orgName", "APEC"] == {"count": 2, "variants": [full]}


def test_shadow_cabinet_is_an_organization_of_its_country():
    found = detect_institutions("Minister w brytyjskim gabinecie cieni powiedziała.")
    assert list(found) == ["Gabinet cieni (Wielka Brytania)"]
    assert detect_institutions("W gabinecie cieni nikt nie milczy.") == {}
