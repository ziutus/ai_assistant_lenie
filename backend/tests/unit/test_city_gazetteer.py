"""Unit tests for library.city_gazetteer — non-LLM canonicalization of
well-known single/hyphenated-word foreign city names (rare toponyms spaCy's
Polish lemmatizer can't reliably reduce to nominative).

Pure functions, no LLM/DB calls.
"""

import pytest

pytest.importorskip("unidecode")

from library import city_gazetteer  # noqa: E402


class TestCanonicalCityName:
    @pytest.mark.parametrize(
        "mention",
        ["Kaliningrad", "Kaliningradu", "Kaliningradzie", "Kaliningradem", "Kaliningradowi", "Kaliningrada"],
    )
    def test_kaliningrad_inflections_doc_11321(self, mention):
        # "Więc coś tam w tym, coś w tym Kaliningradzie jest na rzeczy, tak?"
        assert city_gazetteer.canonical_city_name(mention) == "Kaliningrad"

    @pytest.mark.parametrize("mention", ["kaliningradzki", "Kaliningradzkiego"])
    def test_kaliningrad_adjectives_are_not_the_city(self, mention):
        assert city_gazetteer.canonical_city_name(mention) is None

    @pytest.mark.parametrize("mention", ["Gaza", "Gazę", "Gazy", "Gazie", "Gazą"])
    def test_matches_inflected_gaza(self, mention):
        assert city_gazetteer.canonical_city_name(mention) == "Gaza"

    @pytest.mark.parametrize(
        "mention",
        ["Omdurman", "Omdurmanie", "Omdurmanu", "Omdurmanem", "Omdurmanowi"],
    )
    def test_matches_every_inflected_form_of_omdurman(self, mention):
        assert city_gazetteer.canonical_city_name(mention) == "Omdurman"

    @pytest.mark.parametrize(
        "mention",
        ["Rijad", "Rijadzie", "Rijadu", "Rijadem", "Rijadowi"],
    )
    def test_matches_every_inflected_form_of_rijad(self, mention):
        # doc #10770: "Władze Arabii Saudyjskiej do soboty przedłużyły zamknięcie
        # międzynarodowego lotniska im. króla Chalida w Rijadzie - poinformował Reuters."
        assert city_gazetteer.canonical_city_name(mention) == "Rijad"

    def test_riad_transcription_variant_doc_10872(self):
        # doc #10872: "Ambasada Indii w Riadzie potwierdziła tożsamość pilota i w"
        # "oświadczeniu poinformowała, że znajduje się on w szpitalu w Tabuk".
        assert city_gazetteer.canonical_city_name("Riadzie") == "Rijad"
        assert city_gazetteer.canonical_city_name("Riad") == "Rijad"
        assert city_gazetteer.canonical_city_name("Rijadzie") == "Rijad"
        # An unrelated token exceeds the four-character stem suffix limit.
        assert city_gazetteer.canonical_city_name("Riadabcdefghijkl") is None

    @pytest.mark.parametrize(
        "mention",
        ["Luizjana", "Luizjany", "Luizjanie", "Luizjanę", "Luizjaną", "Luizjano",
         "Luisiana", "Luisianie", "Luisiany", "Luisianę"],
    )
    def test_luisiana_transcription_variant_doc_10872(self, mention):
        # doc #10872: "Obejmie nowe rozszerzone szkolenia na w Luisianie, Mississippi, Task i Hillsdale."
        assert city_gazetteer.canonical_city_name(mention) == "Luizjana"

    @pytest.mark.parametrize("mention", ["Luizjanabcde", "Luisianabcde", "w Luisianie"])
    def test_luizjana_requires_full_match_with_limited_suffix(self, mention):
        # Five-character suffixes exceed the limit; a phrase is not a complete name.
        assert city_gazetteer.canonical_city_name(mention) is None

    @pytest.mark.parametrize("mention,canonical", [
        ("Karolina Północna", "Karolina Północna"),
        ("Karoliny Północnej", "Karolina Północna"),
        ("Karolinie Północnej", "Karolina Północna"),
        ("Karolinę Północną", "Karolina Północna"),
        ("Karolina Północny", "Karolina Północna"),
        ("Karolina Południowa", "Karolina Południowa"),
        ("Karoliny Południowej", "Karolina Południowa"),
        ("Karolinie Południowej", "Karolina Południowa"),
        ("Karolinę Południową", "Karolina Południowa"),
        ("Karolina Południowy", "Karolina Południowa"),
    ])
    def test_carolina_states_doc_11237(self, mention, canonical):
        assert city_gazetteer.canonical_city_name(mention) == canonical

    @pytest.mark.parametrize("mention", ["Texas", "Texasu", "Teksas", "Teksasie", "Teksasu"])
    def test_texas_english_and_polish_spelling_doc_11238(self, mention):
        assert city_gazetteer.canonical_city_name(mention) == "Teksas"

    @pytest.mark.parametrize("mention", ["Karolina Kowalska", "Karolina", "w Karolinie Północnej"])
    def test_carolina_requires_a_complete_state_name(self, mention):
        assert city_gazetteer.canonical_city_name(mention) is None

    @pytest.mark.parametrize("mention", ["Królewiec", "Królewca", "Królewcu", "Królewcem"])
    def test_krolewiec_is_kaliningrad_doc_10872(self, mention):
        # doc #10872: "Rosja grozi wojną o Królewiec", "naszego królewca".
        assert city_gazetteer.canonical_city_name(mention) == "Kaliningrad"

    @pytest.mark.parametrize("mention", ["Królewskie", "królewskimody.pl", "Królewska"])
    def test_royal_adjectives_are_not_kaliningrad(self, mention):
        assert city_gazetteer.canonical_city_name(mention) is None

    def test_rijad_stem_does_not_match_riga(self):
        assert city_gazetteer.canonical_city_name("Riga") is None

    @pytest.mark.parametrize(
        "mention",
        ["Al-Faszir", "Al-Fasziru", "Al-Faszirze", "Al-Faszirem", "Al Faszirze"],
    )
    def test_matches_hyphenated_and_spaced_al_faszir(self, mention):
        assert city_gazetteer.canonical_city_name(mention) == "Al-Faszir"

    @pytest.mark.parametrize(
        "mention",
        ["Al-Ubajjid", "Al-Ubajid", "Al-Ubajjidzie", "Al-Ubajidzie", "Al Ubajjidem"],
    )
    def test_matches_al_ubajjid_spelling_variants(self, mention):
        assert city_gazetteer.canonical_city_name(mention) == "Al-Ubajjid"

    @pytest.mark.parametrize(
        "mention",
        ["Port Sudan", "Port Sudanu", "Port Sudanem", "Port Sudanie"],
    )
    def test_matches_port_sudan_including_genitive_that_leaks_into_entity_text(self, mention):
        """The real-world bug this fixes: "Port Sudanu"/"Port Sudanem" (genitive/
        instrumental) ended up stored as entity_text verbatim (see doc #9394)."""
        assert city_gazetteer.canonical_city_name(mention) == "Port Sudan"

    def test_unrelated_place_returns_none(self):
        assert city_gazetteer.canonical_city_name("Warszawa") is None

    def test_country_name_is_not_matched_as_a_city(self):
        assert city_gazetteer.canonical_city_name("Sudan") is None

    def test_does_not_search_inside_a_sentence(self):
        assert city_gazetteer.canonical_city_name("Ofensywa RSF na Al-Faszir trwa") is None

    def test_blank_mention_returns_none(self):
        assert city_gazetteer.canonical_city_name("   ") is None
