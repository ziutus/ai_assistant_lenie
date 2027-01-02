"""Unit tests for library/ner_client.py — NER microservice client + aggregation."""

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("requests")

import requests  # noqa: E402

from library.ner_client import (  # noqa: E402
    ENTITY_TYPES,
    MAX_TEXT_CHARS,
    _split_rename_org_spans,
    aggregate_entities,
    aggregate_entities_detailed,
    extract_entities,
    extract_entities_strict,
    is_available,
    NERExtractionError,
    warmup_async,
)


def _response(entities):
    resp = MagicMock()
    resp.json.return_value = {"entities": entities}
    resp.raise_for_status.return_value = None
    return resp


class TestHyphenatedPersons:
    @staticmethod
    def spans(text, names):
        return [
            {"text": name, "lemma": lemma, "label": "persName",
             "start": text.index(name), "end": text.index(name) + len(name)}
            for name, lemma in names
        ]

    def test_document_11326_regression(self):
        text = (
            "W poniedziałek zresztą no jest cytowany Kosiniak-Kamysz w amerykańskich mediach, "
            "który powiedział, że nie stać Stanów Zjednoczonych na wycofanie wojsk"
            ". przedstawiane przez Kosiniaka-Kamysza jako element wewnętrznego sporu politycznego w USA"
        )
        raw = self.spans(text, [("Kosiniak", "Kosiniak"), ("Kamysz", "Kamysz"),
                                ("Kosiniaka-Kamysza", "Kosiniak-Kamysza")])
        with patch("library.ner_client.requests.post", return_value=_response(raw)), \
                patch("library.ner_client._service_url", return_value="http://ner:8090"):
            result = extract_entities(text)
        assert result == [
            {"text": "Kosiniak-Kamysz", "lemma": "Kosiniak-Kamysz", "label": "persName",
             "start": raw[0]["start"], "end": raw[1]["end"]},
            raw[2],
        ]
        assert not {"Kosiniak", "Kamysz"}.intersection(entity["text"] for entity in result)

    def test_trump_putin_without_corroboration(self):
        text = "Spotkali się Trump-Putin w Helsinkach."
        raw = self.spans(text, [("Trump", "Trump"), ("Putin", "Putin")])
        with patch("library.ner_client.requests.post", return_value=_response(raw)), \
                patch("library.ner_client._service_url", return_value="http://ner:8090"):
            assert extract_entities(text) == raw

    @pytest.mark.parametrize("separator", [" ", " - ", "--", "–", ", "])
    def test_requires_exact_single_hyphen(self, separator):
        text = f"Kosiniak{separator}Kamysz. Kosiniaka-Kamysza."
        raw = self.spans(text, [("Kosiniak", "Kosiniak"), ("Kamysz", "Kamysz"),
                                ("Kosiniaka-Kamysza", "Kosiniak-Kamysza")])
        with patch("library.ner_client.requests.post", return_value=_response(raw)), \
                patch("library.ner_client._service_url", return_value="http://ner:8090"):
            assert extract_entities(text) == raw

    def test_corroboration_from_later_window(self):
        windows = ["Kosiniak-Kamysz mówi. ", "Słowa Kosiniaka-Kamysza."]
        first = self.spans(windows[0], [("Kosiniak", "Kosiniak"), ("Kamysz", "Kamysz")])
        second = self.spans(windows[1], [("Kosiniaka-Kamysza", "Kosiniak-Kamysza")])
        with patch("library.ner_client._iter_windows", return_value=iter(windows)), \
                patch("library.ner_client.requests.post", side_effect=[_response(first), _response(second)]), \
                patch("library.ner_client._service_url", return_value="http://ner:8090"):
            result = extract_entities("".join(windows))
        assert result == [
            {"text": "Kosiniak-Kamysz", "lemma": "Kosiniak-Kamysz", "label": "persName", "start": 0, "end": 15},
            second[0],
        ]

    @pytest.mark.parametrize("standalone", [False, True])
    def test_document_11342_counts_full_sisi_name_once(self, standalone):
        name = "Abd al-Fattah as-Sisi"
        window = (
            "Przypomnijmy, że w październiku prezydent Egiptu Abd al-Fattah as-Sisi "
            "gościł przywódców Erytrei i Somalii oraz dowódcę sudańskiej armii."
        )
        raw = self.spans(window, [("Abd al-", "Abd al-"), ("Sisi", "Sisi")])
        raw[0]["pos"] = "VERB"
        raw[1]["pos"] = "PROPN"
        if standalone:
            window += " Później Sisi zabrał głos."
            start = window.rindex("Sisi")
            raw.append({**raw[1], "start": start, "end": start + len("Sisi")})

        with (
            patch("library.ner_client.requests.post", return_value=_response(raw)),
            patch("library.ner_client._service_url", return_value="http://ner:8090"),
        ):
            result = extract_entities(window)

        expected = ["Sisi"] if standalone else []
        assert sorted(entity["text"] for entity in result) == [name, *expected]
        groups = aggregate_entities_detailed(result)
        assert groups[("persName", name)]["count"] == 1
        assert groups[("persName", name)]["variants"] == [name]


class TestIceMentions:
    def test_document_11342_full_organization(self):
        text = (
            "Do zabójstwa Prettiego doszło niespełna trzy tygodnie po tym, jak funkcjonariusz "
            "Urzędu do spraw Imigracji i Ceł zastrzelił Rene Good. ICE. Imigracji."
        )
        names = [("Urzędu", "urząd"), ("Imigracji", "Imigracja"), ("Ceł", "Ceł"), ("ICE", "ICE")]
        raw = [
            {"text": name, "lemma": lemma, "label": "orgName", "pos": "PROPN",
             "start": text.index(name), "end": text.index(name) + len(name)}
            for name, lemma in names
        ]
        standalone = text.rindex("Imigracji")
        raw.append({**raw[1], "start": standalone, "end": standalone + len("Imigracji")})
        with (
            patch("library.ner_client.requests.post", return_value=_response(raw)),
            patch("library.ner_client._service_url", return_value="http://ner:8090"),
        ):
            result = extract_entities(text)
        groups = aggregate_entities_detailed(result)
        assert set(groups) == {("orgName", "ICE"), ("orgName", "Imigracja")}
        assert groups[("orgName", "ICE")]["count"] == 2
        assert "Urzędu do spraw Imigracji i Ceł" in groups[("orgName", "ICE")]["variants"]
        assert groups[("orgName", "Imigracja")]["count"] == 1

    @pytest.mark.parametrize("head", ["Urząd", "Urzędu", "Urzędowi", "Urzędem", "Urzędzie"])
    def test_full_name_inflections(self, head):
        name = f"{head} do spraw Imigracji i Ceł"
        with (
            patch("library.ner_client.requests.post", return_value=_response([])),
            patch("library.ner_client._service_url", return_value="http://ner:8090"),
        ):
            groups = aggregate_entities_detailed(extract_entities(name))
        assert groups[("orgName", "ICE")]["count"] == 1
        assert groups[("orgName", "ICE")]["variants"] == [name]

    def test_other_agency_unchanged(self):
        text = "Urzędu Celnego i Ochrony Granic"
        raw = [{"text": text, "lemma": text, "label": "orgName", "start": 0, "end": len(text)}]
        with (
            patch("library.ner_client.requests.post", return_value=_response(raw)),
            patch("library.ner_client._service_url", return_value="http://ner:8090"),
        ):
            assert extract_entities(text) == raw


class TestGluedPersons:
    NOMINATIVE_PERSON = "Animacy=Hum|Case=Nom|Gender=Masc|Number=Sing"
    AL_WADZLI_TOKENS = [("Al", NOMINATIVE_PERSON), ("-", NOMINATIVE_PERSON), ("Wadżli", NOMINATIVE_PERSON)]
    SABA_TOKENS = [
        ("Saba", "Case=Nom|Gender=Fem|Number=Sing"),
        ("Al", "Case=Nom|Gender=Fem|Number=Sing"),
        ("-", "PunctType=Dash"),
        ("Wadżli", NOMINATIVE_PERSON),
    ]

    @staticmethod
    def extract(windows, responses):
        with patch("library.ner_client._iter_windows", return_value=iter(windows)), \
                patch("library.ner_client.requests.post", side_effect=[_response(raw) for raw in responses]), \
                patch("library.ner_client._service_url", return_value="http://ner:8090"):
            return extract_entities("".join(windows))

    @staticmethod
    def span(text, name, lemma, morphs=None, *, tokens=None):
        entity = {"text": name, "lemma": lemma, "label": "persName", "pos": "PROPN",
                  "start": text.index(name), "end": text.index(name) + len(name)}
        if tokens is None and morphs is not None:
            tokens = zip(name.split(), morphs)
        if tokens is not None:
            entity["tokens"] = [{"text": word, "morph": morph} for word, morph in tokens]
        return entity

    @pytest.mark.parametrize("quote,name,lemma,case,other", [
        ("No w każdym razie podczas spotkania z Putinem Gierasimow powiedział, że Rosja jest coraz bliżej",
         "Putinem Gierasimow", "Putin Gierasimow", "Ins", "Gierasimow"),
        ("po konferencji Putina Zełenski powołał się na informacje",
         "Putina Zełenski", "Putin Zełenski", "Gen", "Zełenski"),
    ])
    def test_splits_with_inflected_evidence_in_later_window(self, quote, name, lemma, case, other):
        later = f"Putina i {other}."
        glued = self.span(quote, name, lemma, [f"Case={case}|Gender=Masc", "Case=Nom|Gender=Masc"])
        singles = [self.span(later, "Putina", "Putin"), self.span(later, other, other)]
        result = self.extract([quote, later], [[glued], singles])
        assert [entity["text"] for entity in result] == name.split() + ["Putina", other]
        for entity, token in zip(result, glued["tokens"]):
            assert quote[entity["start"]:entity["end"]] == token["text"]
            assert entity["morph"] == token["morph"]
            assert entity["tokens"] == [token]
        assert aggregate_entities(result) == {("persName", "Putin"): 2, ("persName", other): 2}

    @pytest.mark.parametrize("name,morphs", [
        ("Władimira Putina", ["Case=Acc|Gender=Masc", "Case=Acc|Gender=Masc"]),
        ("Donalda Trumpa", ["Case=Gen|Gender=Masc", "Case=Gen|Gender=Masc"]),
        ("Putinem Gierasimowem", ["Case=Ins|Gender=Masc", "Case=Ins|Gender=Masc"]),
        ("Angelą Merkel", ["Case=Ins|Gender=Fem", "Case=Gen|Gender=Fem"]),
        ("Giorgią Meloni", ["Case=Ins|Gender=Fem", "Case=Nom|Gender=Masc"]),
        ("Kają Kallas", ["Gender=Fem", "Case=Nom|Gender=Fem"]),
        ("Putin Gierasimow", ["Case=Nom|Gender=Masc", "Case=Nom|Gender=Masc"]),
        ("Putinem Gierasimow", ["Case=Ins", "Case=Nom"]),
        ("Putinem Gierasimow", None),
    ])
    def test_preserves_span_despite_singleton_evidence(self, name, morphs):
        later = " i ".join(name.split())
        glued = self.span(name, name, name, morphs)
        singles = [self.span(later, word, word) for word in name.split()]
        assert self.extract([name, later], [[glued], singles]) == [glued, *singles]

    @pytest.mark.parametrize("evidence", [[], ["Putin"], ["Gierasimow"]])
    def test_requires_both_standalone_persons(self, evidence):
        name = "Putinem Gierasimow"
        glued = self.span(name, name, "Putin Gierasimow", ["Case=Ins|Gender=Masc", "Case=Nom|Gender=Masc"])
        later = " i ".join(evidence)
        singles = [self.span(later, word, word) for word in evidence]
        assert self.extract([name, later], [[glued], singles]) == [glued, *singles]

    @pytest.mark.parametrize("full_name,subject_case,expected", [
        ("Władimira Putina", "Nom", ["Putinem", "Gierasimow"]),
        (None, "Nom", ["Putinem Gierasimow"]),
        ("Władimira Putina", "Ins", ["Putinem Gierasimow"]),
    ])
    def test_document_11342_recovers_subject_with_wrong_case(self, full_name, subject_case, expected):
        quote = ("Podczas transmitowanego w telewizji spotkania z Putinem Gierasimow, słynną doktryny "
                 "Gierasimowa, szef sztabu generalnego wygłosił prezentację")
        instrumental = "Animacy=Hum|Case=Ins|Gender=Masc|Number=Sing"
        glued = self.span(quote, "Putinem Gierasimow", "Putin Gierasimow", [instrumental, instrumental])
        context = "Władimira Putina. Putin. Czy Gierasimow. Relacje Gierasimowa."
        evidence = [
            self.span(context, "Putin", "putin"),
            {**self.span(context, "Gierasimow", "Gierasimow"),
             "morph": f"Case={subject_case}|Gender=Masc|Number=Sing"},
            self.span(context, "Gierasimowa", "Gierasimowa"),
        ]
        if full_name:
            evidence.append(self.span(context, full_name, "Władimir Putin"))
        result = self.extract([quote, context], [[glued], evidence])
        assert [entity["text"] for entity in result[:-len(evidence)]] == expected

    def test_document_11342_splits_agency_and_person(self):
        quote = (
            "Przyjął generał Fadjat Al-Wadżli, szef sztabu. "
            "Według jemeńskiej agencji Saba Al-Wadżli zapowiedział, że dowództwo nadal będzie "
            "wspierać jemeńską radę."
        )
        fadjat_morph = "Animacy=Inan|Case=Gen|Gender=Masc|Number=Sing"
        person = self.span(quote, "Fadjat Al-Wadżli", "Fadjat Al-wadżli", tokens=[
            ("Fadjat", fadjat_morph),
            ("Al", "Case=Gen|Gender=Fem|Number=Sing"),
            ("-", "Animacy=Inan|Case=Nom|Gender=Masc|Number=Sing"),
            ("Wadżli", self.NOMINATIVE_PERSON),
        ])
        person.update(pos="NOUN", morph=fadjat_morph)
        glued = self.span(quote, "Saba Al-Wadżli", "Saba Al-Wadżli", tokens=self.SABA_TOKENS)
        result = self.extract([quote], [[person, glued]])

        assert result[0] == person
        assert [(entity["label"], entity["text"], entity["lemma"]) for entity in result[1:]] == [
            ("orgName", "Saba", "Saba"),
            ("persName", "Al-Wadżli", "Al-wadżli"),
        ]
        for entity, tokens in zip(result[1:], (glued["tokens"][:1], glued["tokens"][1:])):
            assert quote[entity["start"]:entity["end"]] == entity["text"]
            assert entity["tokens"] == tokens

    def test_splits_agency_with_standalone_person_in_later_window(self):
        quote = (
            "Według jemeńskiej agencji Saba Al-Wadżli zapowiedział, że dowództwo nadal będzie "
            "wspierać jemeńską radę..."
        )
        glued = self.span(quote, "Saba Al-Wadżli", "Saba Al-Wadżla", tokens=self.SABA_TOKENS)
        later = "Al-Wadżli zapowiedział."
        person = self.span(later, "Al-Wadżli", "Al-Wadżli", tokens=self.AL_WADZLI_TOKENS)
        result = self.extract([quote, later], [[glued], [person]])
        assert [(entity["label"], entity["text"], entity["lemma"]) for entity in result] == [
            ("orgName", "Saba", "Saba"),
            ("persName", "Al-Wadżli", "Al-Wadżli"),
            ("persName", "Al-Wadżli", "Al-Wadżli"),
        ]
        for entity in result[:2]:
            assert quote[entity["start"]:entity["end"]] == entity["text"]
        assert [entity["morph"] for entity in result[:2]] == [
            "Case=Nom|Gender=Fem|Number=Sing", self.NOMINATIVE_PERSON,
        ]
        assert aggregate_entities(result) == {("orgName", "Saba"): 1, ("persName", "Al-Wadżli"): 2}

    def test_keeps_agency_span_with_full_name_only_in_later_window(self):
        quote = "agencji Reuters Smith zapowiedział"
        glued = self.span(quote, "Reuters Smith", "Reuters Smith", [
            "Animacy=Inan|Case=Nom|Gender=Masc|Number=Sing", self.NOMINATIVE_PERSON,
        ])
        later = "John Smith zapowiedział."
        full_name = self.span(later, "John Smith", "John Smith", [self.NOMINATIVE_PERSON] * 2)
        assert self.extract([quote, later], [[glued], [full_name]]) == [glued, full_name]

    @pytest.mark.parametrize("other_name", [None, "John Brown", "REUTERS Smith"])
    def test_keeps_agency_span_without_same_window_corroboration(self, other_name):
        quote = "Według agencji Reuters Smith zapowiedział zmiany."
        if other_name:
            quote += f" Rozmawiał też {other_name}."
        glued = self.span(quote, "Reuters Smith", "Reuters Smith", [self.NOMINATIVE_PERSON] * 2)
        entities = [glued]
        if other_name:
            entities.append(self.span(quote, other_name, other_name, [self.NOMINATIVE_PERSON] * 2))
        assert self.extract([quote], [entities]) == entities

    def test_uses_surface_surname_when_full_name_lemma_has_different_word_count(self):
        quote = "Agencji Reuters Smith zapowiedział. John Paul Smith potwierdził."
        glued = self.span(quote, "Reuters Smith", "Reuters Smith", [self.NOMINATIVE_PERSON] * 2)
        person = self.span(quote, "John Paul Smith", "John Smythe", [self.NOMINATIVE_PERSON] * 3)
        result = self.extract([quote], [[glued, person]])
        assert [(entity["label"], entity["lemma"]) for entity in result] == [
            ("orgName", "Reuters"), ("persName", "Smith"), ("persName", "John Smythe"),
        ]

    def test_keeps_agency_span_when_corroborating_lemmas_disagree(self):
        quote = "Agencji Reuters Smith zapowiedział. John Smith potwierdził."
        glued = self.span(quote, "Reuters Smith", "Reuters Smith", [self.NOMINATIVE_PERSON] * 2)
        person = self.span(quote, "John Smith", "John Smythe", [self.NOMINATIVE_PERSON] * 2)
        later = "Smith wrócił."
        standalone = self.span(later, "Smith", "Smith", [self.NOMINATIVE_PERSON])
        assert self.extract([quote, later], [[glued, person], [standalone]]) == [glued, person, standalone]

    def test_keeps_span_without_agency_indicator(self):
        quote = "Według relacji Saba Al-Wadżli zapowiedział."
        glued = self.span(quote, "Saba Al-Wadżli", "Saba Al-Wadżli", tokens=[
            ("Saba", "Case=Nom|Gender=Fem|Number=Sing"),
            ("Al", "Case=Nom|Gender=Fem|Number=Sing"),
            ("-", self.NOMINATIVE_PERSON),
            ("Wadżli", self.NOMINATIVE_PERSON),
        ])
        later = "Al-Wadżli zapowiedział."
        person = self.span(later, "Al-Wadżli", "Al-Wadżli", tokens=self.AL_WADZLI_TOKENS)
        assert self.extract([quote, later], [[glued], [person]]) == [glued, person]

    def test_keeps_real_full_name_with_separately_attested_parts(self):
        quote = "Rozmawiał z Donaldem Trumpem."
        instrumental = "Animacy=Hum|Case=Ins|Gender=Masc|Number=Sing"
        name = self.span(quote, "Donaldem Trumpem", "Donald Trump", [instrumental, instrumental])
        context = "Donald. Trump. Donald Trump."
        evidence = [
            self.span(context, "Donald", "Donald"),
            {**self.span(context, "Trump", "Trump"), "morph": "Case=Nom|Gender=Masc|Number=Sing"},
            self.span(context, "Donald Trump", "Donald Trump"),
        ]
        assert self.extract([quote, context], [[name], evidence]) == [name, *evidence]

    def test_document_11336_keeps_name_before_collective_subject(self):
        quote = (
            "Z jej danych wynika, że w ramach umowy Kim Dzong Una z Władimirem Putinem Koreańczycy "
            "wysyłani są do pracy przede wszystkim w okolice Moskwy oraz na rosyjski Daleki Wschód, "
            "w okolice Władywostoku."
        )
        glued = self.span(quote, "Władimirem Putinem Koreańczycy", "Władimir Putin Koreańczyk", [
            "Animacy=Hum|Case=Ins|Gender=Masc|Number=Sing",
            "Animacy=Hum|Case=Ins|Gender=Masc|Number=Sing",
            "Animacy=Hum|Case=Nom|Gender=Masc|Number=Plur",
        ])
        result = self.extract([quote], [[glued]])
        assert [entity["text"] for entity in result] == ["Władimirem Putinem"]
        assert quote[result[0]["start"]:result[0]["end"]] == "Władimirem Putinem"
        assert aggregate_entities(result) == {("persName", "Władimir Putin"): 1}

    def test_keeps_three_word_person_name(self):
        name = "Marii Skłodowskiej Curie"
        person = self.span(name, name, "Maria Skłodowska Curie", [
            "Case=Gen|Gender=Fem|Number=Sing",
            "Case=Gen|Gender=Fem|Number=Sing",
            "Case=Nom|Gender=Fem|Number=Sing",
        ])
        assert self.extract([name], [[person]]) == [person]

    def test_document_11336_ethnic_group_replaces_person_and_adds_missed_inflection(self):
        quote = (
            "Amerykanie zablokowali produkcję chińską z Xinjiangu, "
            "za którą w większości odpowiadali więzieni Ujgurowie"
        )
        other = "Tekst o Ujgurach, organizacji Rada Ujgurów i nazwisku Ujgurowski."
        mislabeled = self.span(quote, "Ujgurowie", "Ujgurowie")
        organization = {**self.span(other, "Rada Ujgurów", "Rada Ujgurów"), "label": "orgName"}
        groups = aggregate_entities_detailed(self.extract([quote, other], [[mislabeled], [organization]]))
        assert ("persName", "Ujgurowie") not in groups
        assert groups[("ethnicGroup", "Ujgurowie")]["count"] == 2
        assert groups[("ethnicGroup", "Ujgurowie")]["variants"] == ["Ujgurowie", "Ujgurach"]
        assert ("orgName", "Rada Ujgurów") in groups


class TestDocument11299ForeignMedia:
    """Chapter 4: preserve the foreign media organization through aggregation."""

    def test_the_new_arab_survives_root_x(self):
        sentence = (
            "22 listopada The New Arab, kto jest saudyjski, prawda, powołując się na lokalne "
            "źródła wojskowe, potwierdził koncentrację się Huti, a także intensywne "
            "bombardowania tej koncentracji przez lotnictwo koalicji saudyjskiej."
        )
        surface = "The New Arab"
        assert surface in sentence
        result = aggregate_entities_detailed([
            {"text": surface, "lemma": surface, "label": "orgName", "pos": "X", "morph": "Foreign=Yes"},
        ])
        assert list(result) == [("orgName", surface)]
        assert result[("orgName", surface)]["variants"] == [surface]
        assert result[("orgName", surface)]["count"] == 1

    @pytest.mark.parametrize("surface,label", [
        ("The new Arab", "orgName"), ("The New arab", "orgName"),
        ("The New Arab", "placeName"), ("The New Arab", "geogName"),
        ("The", "orgName"), ("THE New Arab", "orgName"),
    ])
    def test_other_root_x_spans_still_dropped(self, surface, label):
        assert aggregate_entities_detailed([
            {"text": surface, "lemma": surface, "label": label, "pos": "X", "morph": "Foreign=Yes"},
        ]) == {}


class TestDocument11299PersonRepairs:
    """Regressions from document #11299, Polish speech-to-text:

    "pomiędzy generała Abdullah Hamida DBEba. Dbjbe to jest przez rząd z siedzibą w Trypolisie"
    "już nie wiem jak on się teraz nazywa, Haftara i jego syna"
    "Krótko mówiąc, Haftar ma bliskie stosunki z Putinem."
    "Turcja walczyła przeciwko Haftarowi w tej wojnie domowej."
    """

    def test_removes_person_sentence_period_from_surface_and_lemma(self):
        result = aggregate_entities_detailed([
            {"label": "persName", "text": "Abdullah Hamida DBEba.",
             "lemma": "Abdullah Hamida DBEba.", "pos": "PROPN"},
        ])
        assert result == {("persName", "Abdullah Hamida DBEba"): {
            "count": 1, "variants": ["Abdullah Hamida DBEba"], "raw_lemmas": ["Abdullah Hamida DBEba"],
        }}

    @pytest.mark.parametrize("name", ["Jan K.", "John Smith Jr.", "John Smith Sr.",
                                      "John Smith Jun.", "John Smith Sen.", "Jan A.B.C.", "Jan Smith.."])
    def test_preserves_initials_and_abbreviations(self, name):
        result = aggregate_entities_detailed([{"label": "persName", "text": name, "lemma": name}])
        assert result == {("persName", name): {"count": 1, "variants": [name], "raw_lemmas": [name]}}

    def test_initials_only_still_filtered(self):
        assert aggregate_entities_detailed([{"label": "persName", "text": "J. K.", "lemma": "J. K."}]) == {}

    @pytest.mark.parametrize("label", ["orgName", "placeName", "geogName"])
    def test_other_types_keep_period(self, label):
        name = "Abdullah Hamida DBEba."
        assert aggregate_entities_detailed([{"label": label, "text": name, "lemma": name}]) == {
            (label, name): {"count": 1, "variants": [name], "raw_lemmas": [name]},
        }

    @pytest.mark.parametrize("ending", ["owi", "em"])
    @pytest.mark.parametrize("reverse", [False, True])
    def test_folds_genitive_with_bare_and_masculine_evidence(self, ending, reverse):
        entities = [
            {"label": "persName", "text": "Haftara", "lemma": "Haftara", "pos": "PROPN",
             "morph": "Animacy=Hum|Case=Nom|Gender=Masc|Number=Sing"},
            {"label": "persName", "text": "HAFTARA", "lemma": "HAFTARA", "pos": "PROPN"},
            {"label": "persName", "text": "Haftar", "lemma": "Haftar", "pos": "PROPN"},
            {"label": "persName", "text": "Haftar" + ending, "lemma": "Haftar", "pos": "PROPN"},
        ]
        result = aggregate_entities_detailed(entities[::-1] if reverse else entities)
        assert set(result) == {("persName", "Haftar")}
        group = result[("persName", "Haftar")]
        assert set(group) == {"count", "variants", "raw_lemmas"}
        assert group["count"] == 4
        assert {value.casefold() for value in group["variants"]} == {"haftar", "haftara", "haftar" + ending}
        assert {value.casefold() for value in group["raw_lemmas"]} == {"haftar", "haftara"}

    @pytest.mark.parametrize("case", [
        "no_bare", "no_oblique", "feminine", "orgName", "placeName", "geogName",
        "multiword", "other_surface", "other_ending", "short_stem", "vowel_stem",
    ])
    def test_does_not_fold_without_all_evidence(self, case):
        stem = {"multiword": "Halify Haftar", "short_stem": "Lis", "vowel_stem": "Mario"}.get(case, "Haftar")
        label = case if case in {"orgName", "placeName", "geogName"} else "persName"
        folded = stem + ("u" if case == "other_ending" else "a")
        entities = [{"label": label, "text": folded, "lemma": folded}]
        if case != "no_bare":
            entities.append({"label": label, "text": stem, "lemma": stem})
        if case != "no_oblique":
            entities.append({"label": label, "text": stem + "owi", "lemma": stem})
        if case == "feminine":
            entities.append({"label": label, "text": folded, "lemma": folded, "morph": "Case=Nom|Gender=Fem"})
        if case == "other_surface":
            entities.append({"label": label, "text": stem + "y", "lemma": folded})
        result = aggregate_entities_detailed(entities)
        assert len(result) == 2
        assert result[(label, folded)]["count"] == (2 if case in {"feminine", "other_surface"} else 1)


class TestPersonWithLeadingCountry:
    """Doc #11237: "No więc pierwszej reakcji prezydent Salvadoru Bukele wysłał,
    chciał wysłać misję ratunkową."
    """

    def test_merges_country_prefix_into_standalone_surname(self):
        entities = [
            {"label": "persName", "text": "Salvadoru Bukele", "lemma": "Salvadór Bukele", "pos": "PROPN"},
            {"label": "persName", "text": "Bukele", "lemma": "Bukele", "pos": "PROPN"},
            {"label": "persName", "text": "Bukele", "lemma": "Bukele", "pos": "PROPN"},
            {"label": "persName", "text": "Bukelego", "lemma": "Bukele", "pos": "PROPN"},
        ]
        result = aggregate_entities_detailed(entities)
        assert set(result) == {("persName", "Bukele")}
        assert result[("persName", "Bukele")]["count"] == 4
        assert "Salvadoru Bukele" in result[("persName", "Bukele")]["variants"]

    @pytest.mark.parametrize(
        ("surface", "lemma", "standalone", "standalone_lemma"),
        [
            ("Salvadoru Bukelego", "Salvadór Bukele", "Bukele", "Bukele"),
            ("Salvadoru Bukele", "Bukele", "Bukele", "Bukele"),
            ("Salvadoru Bukele", "Salvadór Bukele", ' "Bukelego" ', ' "Bukele" '),
            ("Salvadoru Bukele", "Salvadór Bukele", "Bukele", "Bukelego"),
        ],
    )
    def test_accepts_normalized_standalone_surface_or_lemma(self, surface, lemma, standalone, standalone_lemma):
        result = aggregate_entities_detailed([
            {"label": "persName", "text": surface, "lemma": lemma, "pos": "PROPN"},
            {"label": "persName", "text": standalone, "lemma": standalone_lemma, "pos": "PROPN"},
        ])
        assert "Salvadór Bukele" not in [name for _, name in result]
        assert surface in result[("persName", "Bukele")]["variants"]

    def test_lowercase_standalone_does_not_confirm_surname(self):
        result = aggregate_entities_detailed([
            {"label": "persName", "text": "Salvadoru Bukele", "lemma": "Salvadór Bukele", "pos": "PROPN"},
            {"label": "persName", "text": "bukele", "lemma": "Bukele", "pos": "PROPN"},
        ])
        assert set(result) == {("persName", "Salvadór Bukele")}

    @pytest.mark.parametrize(
        ("surface", "lemma", "standalone"),
        [
            ("Jordan Peterson", "Jordan Peterson", "Peterson"),
            ("Salvadoru Bukele", "Salvadór Bukele", None),
            ("Kuby Wojewodzkiego", "Kuba Wojewodzki", None),
        ],
    )
    def test_keeps_person_without_oblique_country_and_standalone_evidence(self, surface, lemma, standalone):
        entities = [{"label": "persName", "text": surface, "lemma": lemma, "pos": "PROPN"}]
        if standalone:
            entities.append({"label": "persName", "text": standalone, "lemma": standalone, "pos": "PROPN"})
        result = aggregate_entities_detailed(entities)
        assert ("persName", lemma) in result
        assert result[("persName", lemma)]["count"] == 1
        assert len(result) == (2 if standalone else 1)


class TestIsAvailable:
    def test_healthy_service_returns_true(self):
        resp = MagicMock(ok=True)
        with patch("library.ner_client.requests.get", return_value=resp) as mock_get:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert is_available() is True
        assert mock_get.call_args.args[0] == "http://ner:8090/healthz"

    def test_error_status_returns_false(self):
        resp = MagicMock(ok=False)
        with patch("library.ner_client.requests.get", return_value=resp):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert is_available() is False

    def test_unreachable_service_returns_false(self):
        with patch("library.ner_client.requests.get", side_effect=requests.ConnectionError("boom")):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert is_available() is False


class TestExtractEntities:
    def test_returns_entities_from_service(self):
        entities = [{"text": "Donald Tusk", "label": "persName", "lemma": "Donald Tusk", "start": 0, "end": 11}]
        with patch("library.ner_client.requests.post", return_value=_response(entities)) as mock_post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                result = extract_entities("Donald Tusk spotkał się z premierem.")

        assert result == entities
        assert mock_post.call_args.args[0] == "http://ner:8090/ner"

    def test_empty_text_short_circuits(self):
        with patch("library.ner_client.requests.post") as mock_post:
            assert extract_entities("") == []
            assert extract_entities("   ") == []
        mock_post.assert_not_called()

    def test_service_down_returns_empty(self):
        with patch("library.ner_client.requests.post", side_effect=requests.ConnectionError("boom")):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities("tekst") == []

    def test_invalid_json_returns_empty(self):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.side_effect = ValueError("not json")
        with patch("library.ner_client.requests.post", return_value=resp):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities("tekst") == []

    def test_unexpected_payload_shape_returns_empty(self):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"entities": "oops"}
        with patch("library.ner_client.requests.post", return_value=resp):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities("tekst") == []

    def test_markdown_emphasis_blanked_before_sending(self):
        """** glued to a word with no whitespace must not reach the NER service intact
        (backend/library/entity_service.py:129 refresh_document_entities docstring case:
        it used to produce a spurious duplicate orgName entity like "X.**")."""
        text = "źródło w Ministerstwie Aktywów Państwowych.**- Tymczasem ta koalicja"
        with patch("library.ner_client.requests.post", return_value=_response([])) as mock_post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                extract_entities(text)
        sent_text = mock_post.call_args.kwargs["json"]["text"]
        assert "**" not in sent_text
        assert len(sent_text) == len(text)

    def test_long_text_processed_in_windows(self):
        """Tekst dłuższy niż MAX_TEXT_CHARS idzie oknami — wcześniej był ucinany do pierwszego okna."""
        with patch("library.ner_client.requests.post", return_value=_response([])) as mock_post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                extract_entities("x" * (MAX_TEXT_CHARS + 500))
        assert mock_post.call_count == 2
        sent_lengths = [c.kwargs["json"]["text"] for c in mock_post.call_args_list]
        assert [len(t) for t in sent_lengths] == [MAX_TEXT_CHARS, 500]

    def test_window_results_are_concatenated(self):
        first = [{"text": "Tusk", "label": "persName", "lemma": "Tusk"}]
        second = [{"text": "Kijów", "label": "placeName", "lemma": "Kijów"}]
        with patch("library.ner_client.requests.post",
                   side_effect=[_response(first), _response(second)]):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                result = extract_entities("x" * (MAX_TEXT_CHARS + 500))
        assert result == first + second

    def test_window_cut_backs_up_to_whitespace(self):
        """Słowo na granicy okna nie jest przecinane w pół — cięcie cofa się do spacji."""
        text = "a" * (MAX_TEXT_CHARS - 10) + " Konstantynopol upadł"
        with patch("library.ner_client.requests.post", return_value=_response([])) as mock_post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                extract_entities(text)
        windows = [c.kwargs["json"]["text"] for c in mock_post.call_args_list]
        assert any("Konstantynopol" in w for w in windows)
        assert len(windows[0]) == MAX_TEXT_CHARS - 10  # cięcie na spacji, nie w środku słowa

    def test_failed_window_returns_partial_results(self):
        """Padnięcie serwisu w trakcie — zwracamy to, co już zebrano, bez dobijania kolejnych okien."""
        first = [{"text": "Tusk", "label": "persName", "lemma": "Tusk"}]
        with patch("library.ner_client.requests.post",
                   side_effect=[_response(first), requests.ConnectionError("boom")]) as mock_post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                result = extract_entities("x" * (3 * MAX_TEXT_CHARS))
        assert result == first
        assert mock_post.call_count == 2  # trzecie okno pominięte

    def test_strict_first_window_failure_raises(self):
        with patch("library.ner_client.requests.post", side_effect=requests.ConnectionError("boom")):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                with pytest.raises(NERExtractionError, match="window 1"):
                    extract_entities_strict("tekst")

    def test_strict_later_window_failure_discards_partial_result(self):
        first = [{"text": "Tusk", "label": "persName", "lemma": "Tusk"}]
        with patch(
            "library.ner_client.requests.post",
            side_effect=[_response(first), requests.ConnectionError("boom")],
        ):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                with pytest.raises(NERExtractionError, match="window 2"):
                    extract_entities_strict("x" * (MAX_TEXT_CHARS + 500))


def _extract_one(text, surface, lemma, label="orgName"):
    start = text.index(surface)
    entity = {"text": surface, "lemma": lemma, "label": label, "start": start, "end": start + len(surface),
              "pos": "PROPN"}
    with patch("library.ner_client.requests.post", return_value=_response([entity])):
        with patch("library.ner_client._service_url", return_value="http://ner:8090"):
            return extract_entities(text)[0]


class TestHyphenatedCompassSpan:
    """Doc #11263: spaCy cut "Azji Południowo-wschodniej" right before the hyphen."""

    def test_asean_full_name_keeps_the_hyphenated_tail(self):
        text = "Szczyt Stowarzyszenia Narodów Azji Południowo-wschodniej odbędzie się w Manili."
        result = _extract_one(text, "Stowarzyszenia Narodów Azji Południowo",
                              "stowarzyszenie Narodów Azji Południowo")
        assert result["text"] == "Stowarzyszenia Narodów Azji Południowo-wschodniej"
        assert result["lemma"] == "stowarzyszenie Narodów Azji Południowo-wschodniej"
        assert text[result["start"]:result["end"]] == result["text"]

    @pytest.mark.parametrize("label", ["placeName", "geogName", "orgName"])
    @pytest.mark.parametrize("surface,tail", [
        ("Morzu Południowo", "-chińskim"), ("Azji Południowo", "-wschodniej"), ("Afryki Północno", "-zachodniej"),
        ("Ameryce Środkowo", "-Wschodniej"), ("Europie Zachodnio", "-wschodniej"),
    ])
    def test_extends_every_compass_head_and_label(self, label, surface, tail):
        text = f"Mówił o {surface}{tail} regionie."
        result = _extract_one(text, surface, surface, label)
        assert result["text"] == surface + tail
        assert result["end"] == text.index(surface) + len(surface + tail)

    @pytest.mark.parametrize("text,surface", [
        ("Azji Południowo wschodniej.", "Azji Południowo"),   # no hyphen
        ("Azji Południowo - wschodniej.", "Azji Południowo"),  # spaced dash is not a compound
        ("Azji Południowo-", "Azji Południowo"),               # nothing after the hyphen
        ("Azji Południowo-2025", "Azji Południowo"),           # digits are not a word tail
        ("Nowy-Jork", "Nowy"),                                 # not a compass head
        ("Korea-Południowa", "Korea"),                          # head before the hyphen is not on the list
    ])
    def test_leaves_other_spans_untouched(self, text, surface):
        entity = _extract_one(text, surface, surface, "placeName")
        assert entity["text"] == surface
        assert entity["end"] == text.index(surface) + len(surface)

    def test_unrelated_lemma_is_not_extended(self):
        text = "Azji Południowo-wschodniej"
        result = _extract_one(text, "Azji Południowo", "Azja")
        assert result["text"] == "Azji Południowo-wschodniej"
        assert result["lemma"] == "Azja"

    def test_aggregation_groups_the_extended_name(self):
        text = "Stowarzyszenia Narodów Azji Południowo-wschodniej zebrało się."
        result = _extract_one(text, "Stowarzyszenia Narodów Azji Południowo",
                              "stowarzyszenie Narodów Azji Południowo")
        groups = aggregate_entities_detailed([result])
        assert ("orgName", "stowarzyszenie Narodów Azji Południowo-wschodniej") in groups or any(
            key[0] == "orgName" and key[1].endswith("Południowo-wschodniej") for key in groups
        )


class TestTruncatedCountrySpan:
    def test_afp_sentence_merges_saudi_arabia_mentions(self):
        text = (
            'Agencja AFP podkreśliła, że było to "najkrwawsze uderzenie" '
            'na Arabię Saudyjską od ponad dekady. Arabia Saudyjska.'
        )
        start = text.index("Arabię")
        full_start = text.index("Arabia Saudyjska")
        entities = [
            {"text": "Arabię", "lemma": "Arabia", "label": "placeName",
             "start": start, "end": start + len("Arabię"), "pos": "PROPN"},
            {"text": "Arabia Saudyjska", "lemma": "Arabia Saudyjska", "label": "placeName",
             "start": full_start, "end": full_start + len("Arabia Saudyjska"), "pos": "PROPN"},
        ]
        with patch("library.ner_client.requests.post", return_value=_response(entities)):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                result = extract_entities(text)
        assert result[0]["end"] == start + len("Arabię Saudyjską")
        groups = aggregate_entities_detailed(result)
        assert ("placeName", "Arabia") not in groups
        assert groups[("placeName", "Arabia Saudyjska")]["count"] == 2
        assert "Arabię Saudyjską" in groups[("placeName", "Arabia Saudyjska")]["variants"]

    @pytest.mark.parametrize("label", ["placeName", "geogName", "orgName"])
    @pytest.mark.parametrize("surface,next_word", [
        ("Arabia", "Saudyjska"), ("Arabię", "Saudyjską"), ("Arabii", "Saudyjskiej"),
        ("Arabią", "SAUDYJSKĄ"), ("Arabio", "Saudyjskie"), ("ARABIE", "saudyjska"),
    ])
    def test_extends_in_later_window(self, label, surface, next_word):
        window = " " + surface + "\n" + next_word + "."
        entity = {"text": surface, "lemma": "Arabia", "label": label,
                  "start": 1, "end": 1 + len(surface)}
        with patch("library.ner_client.requests.post", side_effect=[_response([]), _response([entity])]) as post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                result = extract_entities("x" * MAX_TEXT_CHARS + window)
        assert post.call_args.kwargs["json"]["text"] == window
        assert result == [{**entity, "text": surface + "\n" + next_word,
                           "lemma": "Arabia Saudyjska", "end": len(window) - 1}]

    @pytest.mark.parametrize("text,surface,label", [
        ("Arabia jest półwyspem.", "Arabia", "placeName"),
        ("na Półwyspie Arabskim", "Półwyspie Arabskim", "geogName"),
        ("Arabia, Saudyjska", "Arabia", "placeName"),
        ("Arabian Saudyjska", "Arabian", "placeName"),
        ("Arabia Saudyjska", "Arabia", "persName"),
        ("Arabia", "Arabia", "placeName"),
        ("Arabia   ", "Arabia", "placeName"),
    ])
    def test_leaves_unmatched_mentions_untouched(self, text, surface, label):
        start = text.index(surface)
        entity = {"text": surface, "lemma": surface, "label": label,
                  "start": start, "end": start + len(surface)}
        expected = dict(entity)
        with patch("library.ner_client.requests.post", return_value=_response([entity])):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities(text) == [expected]

    @pytest.mark.parametrize("offsets", [{}, {"start": 0}, {"end": 6}])
    def test_leaves_legacy_payload_untouched(self, offsets):
        entity = {"text": "Arabię", "lemma": "Arabia", "label": "placeName", **offsets}
        expected = dict(entity)
        with patch("library.ner_client.requests.post", return_value=_response([entity])):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities("Arabię Saudyjską") == [expected]

    def test_does_not_extend_across_window_boundary(self):
        prefix = "x" * (MAX_TEXT_CHARS - len(" Arabię") - 1)
        entity = {"text": "Arabię", "lemma": "Arabia", "label": "placeName",
                  "start": len(prefix) + 1, "end": MAX_TEXT_CHARS - 1}
        expected = dict(entity)
        # Backtracking cuts at the space after Arabię, leaving the adjective in the next window.
        text = prefix + " Arabię Saudyjską"
        with patch("library.ner_client.requests.post", side_effect=[_response([entity]), _response([])]) as post:
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                assert extract_entities(text) == [expected]
        assert post.call_args_list[0].kwargs["json"]["text"].endswith("Arabię")


class TestWarmupAsync:
    def test_fires_probe_in_background(self):
        import threading

        called = threading.Event()

        def fake_post(*args, **kwargs):
            called.set()
            return _response([])

        with patch("library.ner_client.requests.post", side_effect=fake_post):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                warmup_async()
                assert called.wait(timeout=2)

    def test_service_down_does_not_raise(self):
        with patch("library.ner_client.requests.post", side_effect=requests.ConnectionError("boom")):
            with patch("library.ner_client._service_url", return_value="http://ner:8090"):
                warmup_async()  # fire-and-forget — nie może rzucić wyjątku


class TestAggregateEntities:
    def test_groups_inflected_variants_by_lemma(self):
        entities = [
            {"text": "Donald Tusk", "label": "persName", "lemma": "Donald Tusk"},
            {"text": "Tuska", "label": "persName", "lemma": "Tusk"},
            {"text": "Tusk", "label": "persName", "lemma": "Tusk"},
        ]
        assert aggregate_entities(entities) == {
            ("persName", "Donald Tusk"): 1,
            ("persName", "Tusk"): 2,
        }

    def test_falls_back_to_surface_text_without_lemma(self):
        entities = [{"text": "Bosfor", "label": "geogName"}]
        assert aggregate_entities(entities) == {("geogName", "Bosfor"): 1}

    def test_filters_unwanted_types(self):
        entities = [
            {"text": "NATO", "label": "orgName", "lemma": "NATO"},
            {"text": "wtorek", "label": "date", "lemma": "wtorek"},
            {"text": "Warszawa", "label": "placeName", "lemma": "Warszawa"},
        ]
        assert aggregate_entities(entities) == {
            ("orgName", "NATO"): 1,
            ("placeName", "Warszawa"): 1,
        }

    def test_default_types_include_ethnic_groups(self):
        assert ENTITY_TYPES == ("persName", "orgName", "geogName", "placeName", "ethnicGroup")

    def test_organizations_are_persisted_as_their_own_family(self):
        entities = [
            {"text": "Bloomberg", "label": "orgName", "lemma": "Bloomberg", "pos": "PROPN"},
            {"text": "KCNA", "label": "orgName", "lemma": "KCNA", "pos": "PROPN"},
        ]
        assert aggregate_entities(entities) == {
            ("orgName", "Bloomberg"): 1,
            ("orgName", "KCNA"): 1,
        }

    def test_skips_blank_entities(self):
        assert aggregate_entities([{"text": "  ", "label": "persName"}]) == {}

    def test_skips_lowercase_mentions(self):
        """Przymiotniki ('ukraiński') błędnie oznaczane jako placeName — odpadają po wielkości litery."""
        entities = [
            {"text": "ukraiński", "label": "placeName", "lemma": "ukraiński", "pos": "ADJ"},
            {"text": "Ukraina", "label": "placeName", "lemma": "Ukraina"},
        ]
        assert aggregate_entities(entities) == {("placeName", "Ukraina"): 1}

    def test_lowercase_lemma_of_capitalized_mention_is_kept(self):
        """Lemat może zaczynać się małą literą ('kotlina Kłodzki') — filtr patrzy na tekst wzmianki.

        Uses a place outside geo_feature_gazetteer's small curated list — a
        gazetteer-known name is deliberately overridden regardless of case
        (see TestGeoFeatureGazetteerOverride below), so it would not exercise
        this "lemma text-case is irrelevant to the lowercase-mention filter"
        behavior."""
        entities = [{"text": "Kotlinie Kłodzkiej", "label": "geogName", "lemma": "kotlina Kłodzki"}]
        assert aggregate_entities(entities) == {("geogName", "kotlina Kłodzki"): 1}


class TestCityTaggedAsOrganization:
    """Doc #10872: spaCy tagged "do Tela Avivwu" (transcript spelling + genitive) as an organization."""

    def test_org_name_that_is_a_gazetteer_city_becomes_a_place(self):
        entities = [{"text": "Tela Avivwu", "label": "orgName", "lemma": "Tela Avivwu", "pos": "PROPN"}]
        groups = aggregate_entities_detailed(entities)
        assert ("orgName", "Tela Avivwu") not in groups
        assert groups[("placeName", "Tel Awiw")]["variants"] == ["Tela Avivwu"]

    @pytest.mark.parametrize("surface", ["Tel Aviv", "Tel Avivu", "Tela Avivwu", "Tel Awiwu"])
    def test_every_form_of_tel_aviv_folds_into_one_place(self, surface):
        groups = aggregate_entities_detailed([{"text": surface, "label": "placeName", "lemma": surface, "pos": "PROPN"}])
        assert list(groups) == [("placeName", "Tel Awiw")]

    def test_ordinary_organizations_keep_their_label(self):
        entities = [{"text": "Fly Dubai", "label": "orgName", "lemma": "Fly Dubai", "pos": "PROPN"}]
        assert ("orgName", "Fly Dubai") in aggregate_entities_detailed(entities)


class TestStateTaggedAsPerson:
    """Doc #11237: "…w Ohio, Karolina Północna, Karolina Południowa, nawet w Teksasie."""

    @pytest.mark.parametrize("surface,lemma,canonical", [
        ("Karolina Północna", "Karolina Północny", "Karolina Północna"),
        ("Karoliny Południowej", "Karolina Południowy", "Karolina Południowa"),
    ])
    def test_state_tagged_as_person_becomes_a_place(self, surface, lemma, canonical):
        entities = [{"text": surface, "label": "persName", "lemma": lemma, "pos": "PROPN"}]
        groups = aggregate_entities_detailed(entities)
        assert list(groups) == [("placeName", canonical)]
        assert groups[("placeName", canonical)]["variants"] == [surface]

    def test_locative_place_with_unchanged_lemma_becomes_nominative(self):
        surface = "Karolinie Północnej"
        entities = [{"text": surface, "label": "placeName", "lemma": surface, "pos": "PROPN"}]
        assert list(aggregate_entities_detailed(entities)) == [("placeName", "Karolina Północna")]

    @pytest.mark.parametrize("surface", ["Karolina Kowalska", "Karolina"])
    def test_person_keeps_the_person_label(self, surface):
        entities = [{"text": surface, "label": "persName", "lemma": surface, "pos": "PROPN"}]
        assert list(aggregate_entities_detailed(entities)) == [("persName", surface)]


class TestAdjectivalSurnames:
    """spaCy tags Slavic surnames that decline like adjectives POS=ADJ (doc #10872: Zacharowa)."""

    def test_single_word_adjectival_surname_is_kept(self):
        entities = [
            {"text": "Zacharowa", "label": "persName", "lemma": "Zacharowa", "pos": "ADJ"},
            {"text": "Zacharowej", "label": "persName", "lemma": "Zacharowa", "pos": "ADJ"},
        ]
        groups = aggregate_entities_detailed(entities)
        assert groups[("persName", "Zacharowa")]["count"] == 2
        assert groups[("persName", "Zacharowa")]["variants"] == ["Zacharowa", "Zacharowej"]

    def test_lowercase_lemma_falls_back_to_the_surface(self):
        entities = [{"text": "Kowalskiej", "label": "persName", "lemma": "kowalski", "pos": "ADJ"}]
        assert list(aggregate_entities_detailed(entities)) == [("persName", "Kowalskiej")]

    @pytest.mark.parametrize("surface", ["Duży", "Szybka", "Zachodzie", "Zielony", "Wielka"])
    def test_adjectives_without_a_surname_ending_stay_dropped(self, surface):
        # A capitalized adjective that does end like a surname ("Polski") is left to
        # person_context_classifier's single-word review; spaCy labels those placeName anyway.
        assert aggregate_entities_detailed(
            [{"text": surface, "label": "persName", "lemma": surface, "pos": "ADJ"}],
        ) == {}

    def test_place_labelled_adjective_is_still_dropped(self):
        entities = [{"text": "Kaliningradzkiego", "label": "placeName", "lemma": "kaliningradzki", "pos": "ADJ"}]
        assert aggregate_entities_detailed(entities) == {}

    def test_noun_surname_without_pos_is_unchanged(self):
        entities = [{"text": "Zacharowa", "label": "persName", "lemma": "Zacharowa"}]
        assert ("persName", "Zacharowa") in aggregate_entities_detailed(entities)


class TestAggregateEntitiesDetailed:
    def test_collects_distinct_surface_variants_in_seen_order(self):
        entities = [
            {"text": "Kijowie", "label": "placeName", "lemma": "Kijów"},
            {"text": "Kijowa", "label": "placeName", "lemma": "Kijów"},
            {"text": "Kijowa", "label": "placeName", "lemma": "Kijów"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Kijów"): {
                "count": 3,
                "variants": ["Kijowie", "Kijowa"],
                "raw_lemmas": ["Kijów"],
            },
        }

    def test_counts_match_aggregate_entities(self):
        entities = [
            {"text": "Tuska", "label": "persName", "lemma": "Tusk"},
            {"text": "Tusk", "label": "persName", "lemma": "Tusk"},
            {"text": "ukraiński", "label": "placeName", "lemma": "ukraiński"},
        ]
        detailed = aggregate_entities_detailed(entities)
        assert {k: g["count"] for k, g in detailed.items()} == aggregate_entities(entities)


class TestAggregateNormalization:
    @pytest.mark.parametrize("surface,parts", [
        ("  „Departamentu  Obrony na Departament Wojny”  ", ["Departamentu Obrony", "Departament Wojny"]),
        ("Żandarmerii Obrony na Zandarmerii Wojny", ["Żandarmerii Obrony", "Zandarmerii Wojny"]),
        ("Departament Wojny na Departamentu Obrony", ["Departament Wojny", "Departamentu Obrony"]),
    ])
    def test_org_rename_split_normalizes_surface_and_drops_morph(self, surface, parts):
        entity = {"text": surface, "label": "orgName", "lemma": "unused", "pos": "PROPN",
                  "morph": "Case=Gen", "start": 10, "end": 80}
        original = entity.copy()
        mentions, surfaces = _split_rename_org_spans([entity])
        assert mentions == [{"text": part, "lemma": part, "label": "orgName", "pos": "PROPN"} for part in parts]
        assert surfaces == set(parts)
        assert entity == original

    def test_org_rename_split_keeps_unmatched_entity_unchanged(self):
        entity = {"text": "Departament Obrony", "label": "orgName", "lemma": "Departament Obrona",
                  "pos": "NOUN", "morph": "Case=Nom"}
        mentions, surfaces = _split_rename_org_spans([entity])
        assert mentions == [entity]
        assert mentions[0] is entity
        assert surfaces == set()

    @pytest.mark.parametrize("reverse", [False, True])
    def test_doc_10872_org_rename_span_is_split(self, reverse):
        # Real source excerpt from doc #10872; raw spaCy entities below.
        sentence = (
            "...koszulki z napisem To jest wojna, które mają właśnie podkreślać zmianę "
            "Departamentu Obrony na Departament Wojny. No tak, Kongres nie zatwierdził "
            "jeszcze zmiany nazwy..."
        )
        entities = [
            {"text": "Departamentu Obrony na Departament Wojny", "label": "orgName",
             "lemma": "Departament Obrona na Departament Wojna", "pos": "NOUN"},
            {"text": "Departament Wojny", "label": "orgName", "lemma": "Departament Wojna", "pos": "NOUN"},
        ]
        assert all(entity["text"] in sentence for entity in entities)
        if reverse:
            entities.reverse()
        result = aggregate_entities_detailed(entities)
        assert set(result) == {("orgName", "Departamentu Obrony"), ("orgName", "Departament Wojny")}
        assert result[("orgName", "Departamentu Obrony")]["count"] == 1
        assert result[("orgName", "Departament Wojny")]["count"] == 2
        assert result[("orgName", "Departament Wojny")]["variants"] == ["Departament Wojny"]

    @pytest.mark.parametrize("surface", [
        "Polskie Siły Zbrojne na Zachodzie",
        "Delegatury rząd na Kraj",
        "Uniwersytet Medyczny na Pradze",
        "Departament Obrony",
        "Departamentu Obrony Na Departament Wojny",
        "Departamentu Obrony na departament Wojny",
        "Departament Obrony na Departament Wojny na Departament Pokoju",
        "Departament na",
        "Rada Obrony na Rada Wojny",
        "Departament Obrony na Departura Wojny",
    ])
    def test_org_rename_span_leaves_other_names_unchanged(self, surface):
        entity = {"text": surface, "label": "orgName", "lemma": surface, "pos": "NOUN"}
        assert aggregate_entities([entity]) == {("orgName", surface): 1}

    @pytest.mark.parametrize("label", ["persName", "placeName", "geogName", "date"])
    def test_org_rename_span_leaves_other_labels_unchanged(self, label):
        surface = "Departamentu Obrony na Departament Wojny"
        entity = {"text": surface, "label": label, "lemma": surface, "pos": "NOUN"}
        assert aggregate_entities([entity], types=(label,)) == {(label, surface): 1}

    def test_doc_10872_continental_demonym_is_not_a_place(self):
        # Real sentence from doc #10872, chapter 2; raw spaCy entity below.
        sentence = (
            "Zwyczajni Europejczycy są zastraszani apokaliptycznymi scenariuszami, to prawda, "
            "i hybrydowym zagrożeniem rzekomo pochodzącym z naszego kraju."
        )
        entities = [
            {"text": "Europejczycy", "label": "geogName", "lemma": "Europejczyk", "pos": "NOUN"},
        ]
        assert all(entity["text"] in sentence for entity in entities)
        entities += [
            {"text": "Rosji", "label": "placeName", "lemma": "Rosja", "pos": "PROPN"},
            {"text": "Europa", "label": "geogName", "lemma": "Europa", "pos": "PROPN"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Rosja"): {"count": 1, "variants": ["Rosji"], "raw_lemmas": ["Rosja"]},
            ("geogName", "Europa"): {"count": 1, "variants": ["Europa"], "raw_lemmas": ["Europa"]},
        }
        assert aggregate_entities(entities) == {("placeName", "Rosja"): 1, ("geogName", "Europa"): 1}

    @pytest.mark.parametrize("label", ["geogName", "placeName", "orgName", "persName"])
    @pytest.mark.parametrize("pos", ["NOUN", "PROPN", None])
    def test_non_place_demonym_rejection_only_applies_to_place_labels(self, label, pos):
        entities = [{"text": "Europejki", "label": label, "lemma": "Europejka", "pos": pos}]
        expected = {} if label in {"geogName", "placeName"} else {(label, "Europejka"): 1}
        assert aggregate_entities(entities) == expected

    def test_doc_11423_swede_is_a_demonym_but_szwedy_is_a_place(self):
        # "To bardzo dziwne dla Szwedów" (#11423), beside a genuine place name.
        entities = [
            {"text": "Szwedów", "lemma": "Szwed", "label": "placeName", "pos": "NOUN"},
            {"text": "Szwecja", "lemma": "Szwecja", "label": "placeName", "pos": "PROPN"},
            {"text": "Szwedy", "lemma": "Szwedy", "label": "placeName", "pos": "PROPN"},
        ]
        groups = aggregate_entities_detailed(entities)
        sweden = groups[("placeName", "Szwecja")]
        assert sweden["count"] == 2
        assert sweden["country_mentions"][("Szwedów", "Szwed", True)] == 1
        assert groups[("placeName", "Szwedy")]["count"] == 1

    def test_doc_10756_demonyms_merge_with_country_mentions(self):
        # Real sentence from doc #10756; raw NER retained the inflected lemmas.
        sentence = (
            "Iran ma wiele obciążeń, więc chce odwrócić uwagę Amerykanów i Izraelczyków, "
            "tak aby linia frontu przebiegała w Sanie, a nie w Teheranie."
        )
        entities = [
            {"text": "Amerykanów", "label": "placeName", "lemma": "Amerykanów", "pos": "NOUN"},
            {"text": "Izraelczyków", "label": "placeName", "lemma": "Izraelczyków", "pos": "NOUN"},
        ]
        assert all(entity["text"] in sentence for entity in entities)
        entities += [
            {"text": "Stany Zjednoczone", "label": "placeName", "lemma": "Stany Zjednoczone", "pos": "PROPN"},
            {"text": "Izrael", "label": "placeName", "lemma": "Izrael", "pos": "PROPN"},
        ]
        assert aggregate_entities(entities) == {
            ("placeName", "Stany Zjednoczone"): 2,
            ("placeName", "Izrael"): 2,
        }
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Stany Zjednoczone"): {
                "count": 2,
                "variants": ["Amerykanów", "Stany Zjednoczone"],
                "raw_lemmas": ["Amerykanów", "Stany Zjednoczone"],
                "country_mentions": {
                    ("Amerykanów", "Amerykanów", True): 1,
                    ("Stany Zjednoczone", "Stany Zjednoczone", False): 1,
                },
            },
            ("placeName", "Izrael"): {
                "count": 2,
                "variants": ["Izraelczyków", "Izrael"],
                "raw_lemmas": ["Izraelczyków", "Izrael"],
                "country_mentions": {
                    ("Izraelczyków", "Izraelczyków", True): 1,
                    ("Izrael", "Izrael", False): 1,
                },
            },
        }

    def test_doc_11137_nationalities_are_not_separate_places(self):
        # Real sentences from doc #11137 (youtube transcript): "Także kiedyś dominowali Algierczycy
        # dawno temu, teraz już tam Algierczycy są marginesem." / "Zresztą nawet Polacy przecież,
        # którzy tam mieszkają wiedzą o czymś..." — spaCy lemmatized them to "Algierczyk"/"Polak".
        entities = [
            {"text": "Algierczycy", "label": "geogName", "lemma": "Algierczyk", "pos": "NOUN"},
            {"text": "Algierczycy", "label": "geogName", "lemma": "Algierczyk", "pos": "NOUN"},
            {"text": "Polacy", "label": "placeName", "lemma": "Polak", "pos": "NOUN"},
            {"text": "Polsce", "label": "placeName", "lemma": "Polska", "pos": "PROPN"},
        ]
        assert aggregate_entities(entities) == {
            ("geogName", "Algieria"): 2,
            ("placeName", "Polska"): 2,
        }

    @pytest.mark.parametrize("label,expected_label", [
        ("placeName", "placeName"), ("geogName", "geogName"), ("orgName", "placeName"),
    ])
    @pytest.mark.parametrize("pos", ["NOUN", "PROPN"])
    def test_demonym_patterns_apply_to_country_check_labels(self, label, expected_label, pos):
        entities = [{"text": "Amerykanów", "label": label, "lemma": "Amerykanów", "pos": pos}]
        assert aggregate_entities(entities) == {(expected_label, "Stany Zjednoczone"): 1}

    @pytest.mark.parametrize("surface,pos", [
        ("Amerykanów", "ADJ"), ("Amerykanów", "VERB"), ("Izraelski", "ADJ"),
        ("amerykanów", "NOUN"), ("izraelski", "ADJ"),
    ])
    def test_demonym_patterns_preserve_pos_and_case_filters(self, surface, pos):
        entities = [{"text": surface, "label": "placeName", "lemma": surface, "pos": pos}]
        assert aggregate_entities(entities) == {}

    def test_demonym_pattern_does_not_canonicalize_person_label(self):
        entities = [{"text": "Amerykanów", "label": "persName", "lemma": "Amerykanów", "pos": "NOUN"}]
        assert aggregate_entities(entities) == {("persName", "Amerykanów"): 1}

    def test_exact_demonym_keeps_surface_variant(self):
        entities = [{"text": "Turcy", "label": "placeName", "lemma": "Turk", "pos": "NOUN"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Turcja"): {
                "count": 1, "variants": ["Turcy"], "raw_lemmas": ["Turk"],
                "country_mentions": {("Turcy", "Turk", True): 1},
            },
        }

    def test_lowercase_legacy_country_forms_are_rejected(self):
        entities = [
            {"text": "Polska", "label": "placeName", "lemma": "Polska"},
            {"text": "polski", "label": "placeName", "lemma": "polski"},
            {"text": "polska", "label": "placeName", "lemma": "polska"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Polska"): {
                "count": 1,
                "variants": ["Polska"],
                "raw_lemmas": ["Polska"],
            },
        }

    def test_ukraine_case_variants_share_canonical_name(self):
        entities = [
            {"text": "Ukraina", "label": "placeName", "lemma": "Ukraina"},
            {"text": "UKRAINA", "label": "placeName", "lemma": "ukraina"},
        ]
        assert aggregate_entities(entities) == {("placeName", "Ukraina"): 2}

    def test_lowercase_inflected_country_is_rejected_without_pos(self):
        entities = [{"text": "polskiej", "label": "placeName", "lemma": "polski"}]
        assert aggregate_entities(entities) == {}

    def test_person_name_is_never_canonicalized_as_country(self):
        entities = [{"text": "Czechowa", "label": "persName", "lemma": "Czechow", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("persName", "Czechow"): 1}

    def test_initials_only_are_rejected_but_initial_with_surname_stays(self):
        entities = [
            {"text": "A.", "label": "persName", "lemma": "A."},
            {"text": "J. K.", "label": "persName", "lemma": "J. K."},
            {"text": "J. Kowalski", "label": "persName", "lemma": "J. Kowalski"},
        ]
        assert aggregate_entities(entities) == {("persName", "J. Kowalski"): 1}

    def test_curated_demonym_maps_to_country(self):
        entities = [{"text": "Turcy", "label": "placeName", "lemma": "Turk", "pos": "NOUN"}]
        assert aggregate_entities(entities) == {("placeName", "Turcja"): 1}

    def test_kurds_are_not_mapped_to_a_country(self):
        entities = [{"text": "Kurdowie", "label": "placeName", "lemma": "Kurd", "pos": "NOUN"}]
        assert aggregate_entities(entities) == {("placeName", "Kurdowie"): 1}

    def test_truncated_lemma_falls_back_to_full_surface(self):
        entities = [{"text": "Brnem", "label": "placeName", "lemma": "Brn", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("placeName", "Brnem"): 1}

    def test_uppercase_country_abbreviation_maps_to_country(self):
        entities = [{"text": "PL", "label": "geogName", "lemma": "PL", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("geogName", "Polska"): 1}

    def test_mixed_case_country_abbreviation_is_not_mapped(self):
        entities = [{"text": "Pl", "label": "geogName", "lemma": "Pl", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("geogName", "Pl"): 1}

    def test_common_noun_dana_is_rejected_with_pos(self):
        entities = [{"text": "Dana", "label": "persName", "lemma": "Dan", "pos": "NOUN"}]
        assert aggregate_entities(entities) == {}

    def test_dana_is_rejected_when_spacy_marks_it_as_proper_noun(self):
        entities = [{"text": "Dana", "label": "persName", "lemma": "Dan", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {}

    def test_dana_is_kept_without_pos_for_legacy_service(self):
        entities = [{"text": "Dana", "label": "persName", "lemma": "Dan"}]
        assert aggregate_entities(entities) == {("persName", "Dan"): 1}

    def test_doc_11137_sri_lanki_survives_unknown_root_pos(self):
        # Doc #11137: "siły te składają się obecnie z ponad 2000 żołnierzy z Czadu,
        # Salwadoru, Gwatemalii, Jamajki, Mongolii i Sri Lanki."
        entities = [{"label": "placeName", "text": "Sri Lanki", "lemma": "Sri Lanka", "pos": "X"}]
        groups = aggregate_entities_detailed(entities)
        assert ("placeName", "Sri Lanka") in groups
        assert groups[("placeName", "Sri Lanka")]["variants"] == ["Sri Lanki"]

    @pytest.mark.parametrize("surface", ["Warszawa", "warszawa", "sri lanki"])
    def test_unknown_root_pos_does_not_bypass_non_country_or_lowercase_filters(self, surface):
        entities = [{"label": "placeName", "text": surface, "lemma": "Sri Lanka", "pos": "X"}]
        assert aggregate_entities_detailed(entities) == {}

    def test_non_nominal_root_is_rejected(self):
        entities = [{"text": "Polski", "label": "placeName", "lemma": "polski", "pos": "ADJ"}]
        assert aggregate_entities(entities) == {}

    def test_multiword_person_survives_bad_root_pos_and_uses_surface(self):
        entities = [{
            "text": "Kim Jong Sik",
            "label": "persName",
            "lemma": "kto Jong Sik",
            "pos": "ADJ",
        }]
        assert aggregate_entities_detailed(entities) == {
            ("persName", "Kim Jong Sik"): {
                "count": 1,
                "variants": ["Kim Jong Sik"],
                "raw_lemmas": ["Kim Jong Sik"],
            },
        }

    def test_single_word_person_with_bad_root_pos_is_still_rejected(self):
        entities = [{"text": "Pocisków", "label": "persName", "lemma": "pocisk", "pos": "ADJ"}]
        assert aggregate_entities(entities) == {}

    def test_place_labels_merge_and_more_frequent_label_wins(self):
        entities = [
            {"text": "Ukraina", "label": "geogName", "lemma": "Ukraina"},
            {"text": "Ukraina", "label": "placeName", "lemma": "Ukraina"},
            {"text": "UKRAINA", "label": "placeName", "lemma": "ukraina"},
        ]
        assert aggregate_entities(entities) == {("placeName", "Ukraina"): 3}

    def test_unicode_is_normalized_to_nfc_before_grouping(self):
        entities = [
            {"text": "Łódź", "label": "placeName", "lemma": "Łódź"},
            {"text": "Ło\u0301dź", "label": "placeName", "lemma": "Ło\u0301dź"},
        ]
        assert aggregate_entities(entities) == {("placeName", "Łódź"): 2}


class TestNominativePreferenceForMultiwordPlaces:
    """Faza 1: spaCy's Span.lemma_ concatenates per-token lemmas and loses
    Polish adjective agreement for multiword place names ("Morze Czerwone"
    -> lemma "Morze czerwony"). A genuine in-text nominative surface, or
    failing that a real inflected surface, must win over that mangled lemma
    — but never for legacy payloads with no morph data at all (case A/B: has
    positive Case= evidence; case B2 below: none, must not regress)."""

    def test_nominative_and_genitive_merge_with_nominative_display_name(self):
        entities = [
            {"text": "Morze Czerwone", "label": "placeName", "lemma": "Morze czerwony",
             "pos": "NOUN", "morph": "Case=Nom"},
            {"text": "Morza Czerwonego", "label": "placeName", "lemma": "Morze czerwony",
             "pos": "NOUN", "morph": "Case=Gen"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Morze Czerwone"): {
                "count": 2,
                "variants": ["Morze Czerwone", "Morza Czerwonego"],
                "raw_lemmas": ["Morze czerwony"],
            },
        }

    def test_inflected_only_prefers_real_surface_over_mangled_lemma(self):
        """Uses a place outside geo_feature_gazetteer's list — see
        TestGeoFeatureGazetteerOverride below for the gazetteer-covered case
        (e.g. real-world "Morza Czerwonego"), which this fallback no longer
        has to handle on its own."""
        entities = [{"text": "Kotliny Kłodzkiej", "label": "placeName", "lemma": "kotlina kłodzki",
                     "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Kotliny Kłodzkiej"): {
                "count": 1,
                "variants": ["Kotliny Kłodzkiej"],
                "raw_lemmas": ["kotlina kłodzki"],
            },
        }

    def test_legacy_payload_without_morph_keeps_lemma(self):
        """No morph at all (legacy service) must not be treated as proof of
        inflection — regression guard for a lemma that was already fine.
        Uses a place outside geo_feature_gazetteer's list (see module note on
        test_inflected_only_prefers_real_surface_over_mangled_lemma above)."""
        entities = [{"text": "Kotlinie Kłodzkiej", "label": "geogName", "lemma": "kotlina kłodzki"}]
        assert aggregate_entities(entities) == {("geogName", "kotlina kłodzki"): 1}

    def test_single_word_place_is_unaffected(self):
        entities = [{"text": "Kijowa", "label": "placeName", "lemma": "Kijów", "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities(entities) == {("placeName", "Kijów"): 1}

    def test_multiword_person_is_unaffected_by_place_nominative_logic(self):
        entities = [{"text": "Angela Merkel", "label": "persName", "lemma": "Angela merkel",
                     "pos": "NOUN", "morph": "Case=Nom"}]
        assert aggregate_entities(entities) == {("persName", "Angela merkel"): 1}

    def test_labels_merge_and_nominative_wins_despite_fewer_mentions(self):
        """Nominative under geogName (1x), inflected-only under placeName
        (5x) — cross-label merge must not let the more frequent inflected
        form outvote the grammatically correct nominative."""
        entities = [
            {"text": "Morze Czerwone", "label": "geogName", "lemma": "Morze czerwony",
             "pos": "NOUN", "morph": "Case=Nom"},
            *[{"text": "Morza Czerwonego", "label": "placeName", "lemma": "Morze czerwony",
               "pos": "NOUN", "morph": "Case=Gen"}] * 5,
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Morze Czerwone"): {
                "count": 6,
                "variants": ["Morze Czerwone", "Morza Czerwonego"],
                "raw_lemmas": ["Morze czerwony"],
            },
        }

    def test_country_priority_beats_nominative_surface_spelling(self):
        """A multiword country already resolves deterministically via the
        gazetteer — the nominative-preference path must not run at all, so
        the canonical spelling (not a differently-cased in-text surface)
        wins even when that surface happens to carry Case=Nom."""
        entities = [{"text": "Zjednoczone emiraty Arabskie", "label": "placeName",
                     "lemma": "zjednoczyć Emirat Arabski", "pos": "NOUN", "morph": "Case=Nom"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Zjednoczone Emiraty Arabskie"): {
                "count": 1,
                "variants": ["Zjednoczone emiraty Arabskie"],
                "raw_lemmas": ["zjednoczyć Emirat Arabski"],
            },
        }


class TestGeoFeatureGazetteerOverride:
    """A small curated gazetteer (geo_feature_gazetteer.py) of well-known
    seas/straits/gulfs/canals fixes the case TestNominativePreferenceForMultiwordPlaces
    documents as an open gap: a multiword geogName/placeName mentioned only in
    inflected cases, with no in-text nominative to prefer and morph evidence
    that would otherwise make tier 2 keep the (grammatically wrong) inflected
    surface as the display name — e.g. real documents storing "Zatoki Perskiej"/
    "Morza Czerwonego" as entity_text, which the geocoder then can't resolve."""

    def test_inflected_only_mention_resolves_to_canonical_name(self):
        entities = [{"text": "Morza Czerwonego", "label": "geogName", "lemma": "Morze czerwony",
                     "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Morze Czerwone"): {
                "count": 1,
                "variants": ["Morza Czerwonego"],
                "raw_lemmas": ["Morze czerwony"],
            },
        }

    def test_palatalized_locative_variant_resolves(self):
        """"Zatoce Perskiej" (zatoka -> zatoce, k/c palatalization) is not
        reachable by a plain "zatok*" stem — geo_feature_gazetteer.py carries
        a second "zatoc*" variant for exactly this."""
        entities = [{"text": "Zatoce Perskiej", "label": "geogName", "lemma": "zatoka perski",
                     "pos": "NOUN", "morph": "Case=Loc"}]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Zatoka Perska"): {
                "count": 1,
                "variants": ["Zatoce Perskiej"],
                "raw_lemmas": ["zatoka perski"],
            },
        }

    def test_no_morph_evidence_still_resolves(self):
        """Unlike the generic nominative-preference path, a gazetteer match
        does not need morph case evidence — it's a deterministic dictionary
        lookup, not a guess."""
        entities = [{"text": "Cieśninie Ormuz", "label": "geogName", "lemma": "cieśnina Ormuz"}]
        assert aggregate_entities(entities) == {("geogName", "Cieśnina Ormuz"): 1}

    def test_differently_cased_mentions_merge_into_one_group(self):
        entities = [
            {"text": "Morza Czerwonego", "label": "geogName", "lemma": "Morze czerwony",
             "pos": "NOUN", "morph": "Case=Gen"},
            {"text": "Morzem Czerwonym", "label": "placeName", "lemma": "Morze czerwony",
             "pos": "NOUN", "morph": "Case=Inst"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Morze Czerwone"): {
                "count": 2,
                "variants": ["Morza Czerwonego", "Morzem Czerwonym"],
                "raw_lemmas": ["Morze czerwony"],
            },
        }

    def test_unknown_multiword_place_is_unaffected(self):
        """A place outside the small curated list still falls through to the
        generic nominative-preference logic (Tier 2: real surface, not the
        mangled lemma)."""
        entities = [{"text": "Kotliny Kłodzkiej", "label": "geogName", "lemma": "kotlina kłodzki",
                     "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities(entities) == {("geogName", "Kotliny Kłodzkiej"): 1}


class TestCityGazetteerOverride:
    """A small curated gazetteer (city_gazetteer.py) of well-known foreign
    cities fixes the single-word counterpart of TestGeoFeatureGazetteerOverride's
    gap: NOMINATIVE_PREFERENCE_TYPES never applies to a single-word surface, so
    a rare city name mentioned only in an inflected case (e.g. "Omdurmanie",
    the doc #9394 investigation this module fixes) had no path back to its
    nominative form and the geocoder was asked to resolve the inflected string."""

    def test_single_word_inflected_only_mention_resolves_to_canonical_name(self):
        entities = [{"text": "Omdurmanie", "label": "placeName", "lemma": "Omdurmanie",
                     "pos": "NOUN", "morph": "Case=Loc"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Omdurman"): {
                "count": 1,
                "variants": ["Omdurmanie"],
                "raw_lemmas": ["Omdurmanie"],
            },
        }

    def test_luisiana_transcription_variant_doc_10872(self):
        entities = [{"text": "Luisianie", "label": "placeName", "lemma": "Luisianie", "pos": "NOUN"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Luizjana"): {
                "count": 1,
                "variants": ["Luisianie"],
                "raw_lemmas": ["Luisianie"],
            },
        }
        assert aggregate_entities(entities) == {("placeName", "Luizjana"): 1}

    @pytest.mark.parametrize("lemma", ["Kaliningradzie", "Kaliningrada"])
    def test_kaliningrad_groups_merge_doc_11321(self, lemma):
        # "Więc coś tam w tym, coś w tym Kaliningradzie jest na rzeczy, tak?"
        entities = [
            {"text": "Kaliningradzie", "label": "geogName", "lemma": lemma, "pos": "NOUN", "morph": "Case=Loc"},
            {"text": "Kaliningrad", "label": "placeName", "lemma": "Kaliningrad", "pos": "NOUN", "morph": "Case=Nom"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Kaliningrad"): {
                "count": 2,
                "variants": ["Kaliningradzie", "Kaliningrad"],
                "raw_lemmas": [lemma, "Kaliningrad"],
            },
        }

    def test_gaza_accusative_resolves_to_canonical_name(self):
        """doc #9394: the only mention is accusative ``Gazę``."""
        entities = [{"text": "Gazę", "label": "placeName", "lemma": "Gazę",
                     "pos": "NOUN", "morph": "Case=Acc"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Gaza"): {
                "count": 1,
                "variants": ["Gazę"],
                "raw_lemmas": ["Gazę"],
            },
        }

    def test_hyphenated_city_resolves_across_spelling_variants(self):
        entities = [
            {"text": "Al-Fasziru", "label": "geogName", "lemma": "Al-Fasziru", "pos": "NOUN", "morph": "Case=Gen"},
            {"text": "Al-Faszir", "label": "placeName", "lemma": "Al-Faszir", "pos": "NOUN", "morph": "Case=Nom"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Al-Faszir"): {
                "count": 2,
                "variants": ["Al-Fasziru", "Al-Faszir"],
                "raw_lemmas": ["Al-Fasziru", "Al-Faszir"],
            },
        }

    def test_no_morph_evidence_still_resolves(self):
        """Unlike the generic nominative-preference path (which needs morph
        Case evidence and only fires for multiword surfaces anyway), a
        gazetteer match is a deterministic dictionary lookup."""
        entities = [{"text": "Port Sudanu", "label": "placeName", "lemma": "Port Sudanu"}]
        assert aggregate_entities(entities) == {("placeName", "Port Sudan"): 1}

    def test_unknown_single_word_place_is_unaffected(self):
        """A place outside the small curated list still falls through to the
        legacy lemma-based path — this gazetteer never invents a canonical
        form for a city it doesn't know."""
        entities = [{"text": "Kostiu", "label": "placeName", "lemma": "Kostiu"}]
        assert aggregate_entities(entities) == {("placeName", "Kostiu"): 1}


class TestRegionGazetteerOverride:
    """A small curated gazetteer (region_gazetteer.py) of well-known foreign
    administrative regions/states fixes a third variant of the same bug:
    doc #9394's "stolicą Kordofanu Północnego" (genitive, only mention in the
    text) kept the spaCy lemma unchanged instead of reducing to the nominative
    "Kordofan Północny" — sending the mangled genitive string to LocationIQ,
    which returned an unrelated Warsaw waterworks station."""

    def test_single_mention_inflected_form_resolves_to_canonical_name(self):
        entities = [{"text": "Kordofanu Północnego", "label": "placeName", "lemma": "Kordofanu Północnego",
                     "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Kordofan Północny"): {
                "count": 1,
                "variants": ["Kordofanu Północnego"],
                "raw_lemmas": ["Kordofanu Północnego"],
            },
        }

    def test_no_morph_evidence_still_resolves(self):
        entities = [{"text": "Kordofanu Północnego", "label": "placeName", "lemma": "Kordofanu Północnego"}]
        assert aggregate_entities(entities) == {("placeName", "Kordofan Północny"): 1}

    def test_unknown_region_is_unaffected(self):
        """A region outside the small curated list still falls through to the
        legacy lemma-based path — this gazetteer never invents a canonical
        form for a region it doesn't know."""
        entities = [{"text": "Kordofanu Południowego", "label": "placeName", "lemma": "Kordofanu Południowego"}]
        assert aggregate_entities(entities) == {("placeName", "Kordofanu Południowego"): 1}


class TestGeopoliticalRegionGazetteerOverride:
    """A small curated gazetteer (geopolitical_region_gazetteer.py) of
    well-known geopolitical macro-regions with no reliable LocationIQ geocode
    (doc #9394's "na Sahelu" — the only live hit is a specific Burkina Faso
    province, correctly rejected by is_plausible_match()). Disjoint from
    geo_feature/city/region gazetteers, checked last."""

    def test_single_mention_inflected_form_resolves_to_canonical_name(self):
        entities = [{"text": "Sahelu", "label": "geogName", "lemma": "Sahelu"}]
        assert aggregate_entities_detailed(entities) == {
            ("geogName", "Sahel"): {
                "count": 1,
                "variants": ["Sahelu"],
                "raw_lemmas": ["Sahelu"],
            },
        }

    def test_no_morph_evidence_still_resolves(self):
        entities = [{"text": "Bliskim Wschodzie", "label": "geogName", "lemma": "Bliskim Wschodzie"}]
        assert aggregate_entities(entities) == {("geogName", "Bliski Wschód"): 1}

    def test_document_11342_folds_donbas_into_one_place(self):
        # "zdobędą resztę Donbasu", "zajmie Donbas", "miast w Donbasie"
        entities = [
            {"text": "Donbasu", "label": "placeName", "lemma": "Donbas"},
            {"text": "Donbas", "label": "orgName", "lemma": "Donbas"},
            {"text": "Donbasie", "label": "orgName", "lemma": "Donbas"},
            {"text": "Donbasie", "label": "geogName", "lemma": "Donbas"},
            {"text": "Batalion Donbas", "label": "orgName", "lemma": "Batalion Donbas"},
        ]
        result = aggregate_entities_detailed(entities)
        assert set(result) == {("placeName", "Donbas"), ("orgName", "Batalion Donbas")}
        assert result["placeName", "Donbas"]["count"] == 4
        assert set(result["placeName", "Donbas"]["variants"]) == {"Donbas", "Donbasu", "Donbasie"}

    def test_unknown_region_is_unaffected(self):
        """A region outside the small curated list still falls through to the
        legacy lemma-based path — this gazetteer never invents a canonical
        form for a region it doesn't know."""
        entities = [{"text": "Dalekim Wschodzie", "label": "geogName", "lemma": "Dalekim Wschodzie"}]
        assert aggregate_entities(entities) == {("geogName", "Dalekim Wschodzie"): 1}


class TestCountryDetectedUnderOrgName:
    """Faza 4: spaCy occasionally tags a country as orgName (participle-heavy
    names like "Zjednoczone Emiraty Arabskie" get parsed as if headed by a
    verb, e.g. lemma "zjednoczyć..."). A confirmed gazetteer match must pull
    that mention into the same place entity, always resolve it as a place, and
    keep it out of the org registry."""

    def test_orgname_country_merges_with_place_label_mention(self):
        entities = [
            {"text": "Wielka Brytania", "label": "orgName", "lemma": "wielki Brytania", "pos": "NOUN"},
            {"text": "Wielkiej Brytanii", "label": "placeName", "lemma": "Wielka Brytania", "pos": "NOUN"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Wielka Brytania"): {
                "count": 2,
                "variants": ["Wielka Brytania", "Wielkiej Brytanii"],
                "raw_lemmas": ["wielki Brytania", "Wielka Brytania"],
            },
        }

    def test_orgname_country_alone_is_reclassified_to_placename(self):
        """A country mentioned exclusively under orgName remains a place."""
        entities = [{"text": "Wielka Brytania", "label": "orgName", "lemma": "wielki Brytania", "pos": "NOUN"}]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Wielka Brytania"): {
                "count": 1,
                "variants": ["Wielka Brytania"],
                "raw_lemmas": ["wielki Brytania"],
            },
        }

    def test_arabia_saudyjska_orgname_only_is_reclassified_to_placename(self):
        """Doc #9394 labels only-country mentions as orgName, including
        "Stany Zjednoczone, Egipt, Arabia Saudyjska i Zjednoczone Emiraty
        Arabskie"."""
        entities = [
            {"text": "Arabia Saudyjska", "label": "orgName", "lemma": "Arabia Saudyjska", "pos": "NOUN"},
            {"text": "Arabia Saudyjska", "label": "orgName", "lemma": "Arabia Saudyjska", "pos": "NOUN"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("placeName", "Arabia Saudyjska"): {
                "count": 2,
                "variants": ["Arabia Saudyjska"],
                "raw_lemmas": ["Arabia Saudyjska"],
            },
        }

    def test_ordinary_organization_is_unaffected(self):
        entities = [{"text": "Interia", "label": "orgName", "lemma": "Interia", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("orgName", "Interia"): 1}

    def test_organization_and_country_with_same_country_name_never_confused(self):
        """A country and an ordinary orgName group must never collide just
        because they end up in the same 'place' family bucket by accident —
        only a genuine gazetteer match joins family 'place'."""
        entities = [
            {"text": "Bank Anglii", "label": "orgName", "lemma": "Bank Anglia", "pos": "NOUN"},
            {"text": "Wielka Brytania", "label": "placeName", "lemma": "Wielka Brytania", "pos": "NOUN"},
        ]
        result = aggregate_entities_detailed(entities)
        assert result == {
            ("orgName", "Bank Anglia"): {"count": 1, "variants": ["Bank Anglii"], "raw_lemmas": ["Bank Anglia"]},
            ("placeName", "Wielka Brytania"): {
                "count": 1, "variants": ["Wielka Brytania"], "raw_lemmas": ["Wielka Brytania"],
            },
        }


class TestNominativePreferenceForOrganizations:
    """Faza 5: the same mangled-lemma bug (Faza 1) also hits multiword
    organization names, e.g. "Siły Zbrojne Sudanu" -> lemma
    "siła Zbrojny Sudan" (singular noun + wrong-agreement adjective)."""

    def test_nominative_surface_preferred_over_mangled_org_lemma(self):
        entities = [
            {"text": "Siły Zbrojne Sudanu", "label": "orgName", "lemma": "siła Zbrojny Sudan",
             "pos": "NOUN", "morph": "Case=Nom"},
            {"text": "Siłom Zbrojnym Sudanu", "label": "orgName", "lemma": "siła Zbrojny Sudan",
             "pos": "NOUN", "morph": "Case=Dat"},
        ]
        assert aggregate_entities_detailed(entities) == {
            ("orgName", "Siły Zbrojne Sudanu"): {
                "count": 2,
                "variants": ["Siły Zbrojne Sudanu", "Siłom Zbrojnym Sudanu"],
                "raw_lemmas": ["siła Zbrojny Sudan"],
            },
        }

    def test_inflected_only_org_prefers_real_surface_over_mangled_lemma(self):
        entities = [{"text": "Sił Zbrojnych Sudanu", "label": "orgName", "lemma": "siła Zbrojny Sudan",
                     "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities_detailed(entities) == {
            ("orgName", "Sił Zbrojnych Sudanu"): {
                "count": 1,
                "variants": ["Sił Zbrojnych Sudanu"],
                "raw_lemmas": ["siła Zbrojny Sudan"], "inflected_only": True,
            },
        }

    def test_single_word_organization_is_unaffected(self):
        entities = [{"text": "Bloomberga", "label": "orgName", "lemma": "Bloomberg", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("orgName", "Bloomberg"): 1}

    def test_genitive_only_four_word_org_prefers_surface_over_mangled_lemma(self):
        """Doc #9394: "mówi Jonas Horner z Europejskiej Rady Spraw Zagranicznych" —
        the organization is mentioned exactly once, in genitive case, so the
        legacy lemma path would have produced "europejski rada sprawa
        zagraniczny" (this exact mangled string was the organization's stored
        canonical_name before the Faza 1/5 fix landed, org id 485, created
        2026-08-14 — a week before this preference was extended to orgName)."""
        entities = [{"text": "Europejskiej Rady Spraw Zagranicznych", "label": "orgName",
                     "lemma": "europejski rada sprawa zagraniczny", "pos": "NOUN", "morph": "Case=Gen"}]
        assert aggregate_entities_detailed(entities) == {
            ("orgName", "Europejskiej Rady Spraw Zagranicznych"): {
                "count": 1,
                "variants": ["Europejskiej Rady Spraw Zagranicznych"],
                "raw_lemmas": ["europejski rada sprawa zagraniczny"], "inflected_only": True,
            },
        }


class TestQuoteStrippedMentions:
    """spaCy glues source-text quotation marks onto entity spans (doc 9394:
    'jako "sudańskie Bractwo Muzułmańskie", zostali' -> span 'Bractwo
    Muzułmańskie"', lemma 'bractwo Muzułmański"') — both used to reach
    document_entities/organizations with the stray '"'."""

    def test_dangling_quote_stripped_from_surface_and_lemma(self):
        entities = [{
            "text": 'Bractwo Muzułmańskie"', "label": "orgName",
            "lemma": 'bractwo Muzułmański"', "pos": "NOUN",
        }]
        assert aggregate_entities(entities) == {("orgName", "bractwo Muzułmański"): 1}

    def test_variants_carry_cleaned_surfaces(self):
        entities = [
            {"text": '"Financial Times"', "label": "orgName", "lemma": '"Financial Times"',
             "pos": "PROPN"},
            {"text": "Financial Times", "label": "orgName", "lemma": "Financial Times",
             "pos": "PROPN"},
        ]
        detailed = aggregate_entities_detailed(entities)
        assert list(detailed.keys()) == [("orgName", "Financial Times")]
        group = detailed[("orgName", "Financial Times")]
        assert group["count"] == 2
        assert group["variants"] == ["Financial Times"]

    def test_inner_quoted_person_nickname_is_preserved(self):
        entities = [{"text": "Aleksander „Rocky”", "label": "persName",
                     "lemma": "Aleksander „Rocky”", "pos": "PROPN"}]
        assert aggregate_entities(entities) == {("persName", "Aleksander „Rocky”"): 1}
