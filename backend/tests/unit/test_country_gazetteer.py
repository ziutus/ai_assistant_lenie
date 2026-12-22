"""Unit tests for library.country_gazetteer — non-LLM country detection.

Pure functions, no LLM/DB calls.
"""

import pytest

pytest.importorskip("unidecode")

from library import country_gazetteer  # noqa: E402


class TestDetectCountries:
    def test_finds_country_by_nominative_name(self):
        found = country_gazetteer.detect_countries("Polska ogłosiła nowy program zbrojeniowy.")
        assert "polska" in [c.slug for c in found]

    def test_finds_country_by_inflected_form(self):
        found = country_gazetteer.detect_countries("Wczoraj prezydent odwiedził Ukrainę i rozmawiał z ministrem.")
        assert "ukraina" in [c.slug for c in found]

    def test_finds_country_by_adjective_form(self):
        found = country_gazetteer.detect_countries("Rosyjska armia wycofała się z regionu.")
        assert "rosja" in [c.slug for c in found]

    def test_handles_irregular_adjective_stem(self):
        # niemiecki dzieli inny rdzeń niż Niemcy (epenteza), wymaga osobnego wariantu
        found = country_gazetteer.detect_countries("Niemiecki rząd zapowiedział zmiany budżetowe.")
        assert "niemcy" in [c.slug for c in found]

    def test_multiword_country_name_matched_as_phrase(self):
        found = country_gazetteer.detect_countries("Korea Północna przeprowadziła kolejny test rakietowy.")
        slugs = [c.slug for c in found]
        assert "korea-polnocna" in slugs
        assert "korea-poludniowa" not in slugs

    def test_no_countries_returns_empty_list(self):
        found = country_gazetteer.detect_countries("To jest zdanie bez żadnego kraju.")
        assert found == []

    def test_result_sorted_by_name(self):
        found = country_gazetteer.detect_countries("Polska i Niemcy podpisały porozumienie.")
        names = [c.name_pl for c in found]
        assert names == sorted(names)

    def test_diacritics_normalized_matching(self):
        # Duży fragment tekstu bez polskich znaków diakrytycznych (np. skopiowany z ASCII źródła)
        found = country_gazetteer.detect_countries("francuski rzad ogłosił nowe sankcje wobec ukrainy")
        slugs = [c.slug for c in found]
        assert "francja" in slugs
        assert "ukraina" in slugs


class TestSlugConvention:
    def test_slug_matches_kraj_prefix_convention(self):
        found = country_gazetteer.detect_countries("Arabia Saudyjska zwiększyła wydobycie ropy.")
        assert any(c.slug == "arabia-saudyjska" for c in found)


class TestCanonicalCountryName:
    @pytest.mark.parametrize(
        ("mention", "expected"),
        [("Salvadoru", None), ("Salvador", None), ("Salwadoru", "Salwador")],
    )
    def test_salvador_genitive_does_not_match_given_name(self, mention, expected):
        assert country_gazetteer.canonical_country_name(mention) == expected

    @pytest.mark.parametrize("mention", ["Polska", "polska", "polski", "polskiej"])
    def test_matches_one_complete_country_mention(self, mention):
        assert country_gazetteer.canonical_country_name(mention) == "Polska"

    def test_does_not_search_inside_a_sentence(self):
        assert country_gazetteer.canonical_country_name("Rozmowy z Polską") is None

    @pytest.mark.parametrize(
        ("mention", "country"),
        [
            ("Iranem", "Iran"),
            ("Rosjanie", "Rosja"),
            ("Ukraińcami", "Ukraina"),
            ("włoskiej", "Włochy"),
        ],
    )
    def test_accepts_inflection_with_up_to_four_suffix_chars(self, mention, country):
        assert country_gazetteer.canonical_country_name(mention) == country

    def test_rejects_longer_word_that_only_shares_country_stem(self):
        assert country_gazetteer.canonical_country_name("Włoszczowa") is None

    @pytest.mark.parametrize(
        "mention",
        ["Emiraty Arabskie", "Emiratów Arabskich", "Emiratami Arabskimi", "Zjednoczone Emiraty Arabskie"],
    )
    def test_short_form_uae_name_matches_without_zjednoczone(self, mention):
        """'Emiraty Arabskie' (common short form, no 'Zjednoczone') used to
        fall through both variants: the 3-token pattern requires
        'Zjednoczone', the bare 'emirat*' pattern is single-token and can't
        fullmatch a two-word mention."""
        assert country_gazetteer.canonical_country_name(mention) == "Zjednoczone Emiraty Arabskie"

    def test_bare_emiraty_still_matches_via_single_token_variant(self):
        assert country_gazetteer.canonical_country_name("Emiraty") == "Zjednoczone Emiraty Arabskie"


class TestStripLeadingObliqueCountry:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Salwadoru Bukele", ("Bukele", "Salwador", 1)),
            ("Salvadoru Bukele", ("Bukele", "Salwador", 1)),
            ("Francji Macron", ("Macron", "Francja", 1)),
            ("Stanow Zjednoczonych Trump", ("Trump", "Stany Zjednoczone", 2)),
            ("Kuba Wojewodzki", None),
            ("Jordan Peterson", None),
            ("Salwadoru", None),
            ("Salwadoru bukele", None),
            ("Francji Emmanuel macron", None),
            ("Zjednoczonych Emiratow Arabskich Trump", ("Trump", "Zjednoczone Emiraty Arabskie", 3)),
        ],
    )
    def test_strips_only_oblique_country_before_capitalized_remainder(self, text, expected):
        assert country_gazetteer.strip_leading_oblique_country(text) == expected


class TestDominikanaRegression:
    """doc #11237: „…masowy eksodus do Republiki Dominikańskiej. Yyy, natomiast…”."""

    @pytest.mark.parametrize(
        "mention",
        [
            "Republiki Dominikańskiej",
            "Republika Dominikańska",
            "Dominikańskiej",
            "Dominikańska",
            "Dominikana",
            "Dominikany",
        ],
    )
    def test_canonical_dominikana(self, mention):
        assert country_gazetteer.canonical_country_name(mention) == "Dominikana"

    @pytest.mark.parametrize("mention", ["Dominika", "Dominiki", "Dominice", "Dominikę", "Dominiką"])
    def test_canonical_dominika(self, mention):
        assert country_gazetteer.canonical_country_name(mention) == "Dominika"

    def test_detects_dominikana_without_dominika(self):
        found = country_gazetteer.detect_countries("…masowy eksodus do Republiki Dominikańskiej. Yyy, natomiast…")
        names = {country.name_pl for country in found}
        assert "Dominikana" in names
        assert "Dominika" not in names

    @pytest.mark.parametrize("mention", ["Dominikanie", "dominikanin"])
    def test_existing_dominikana_stem_overmatch_is_preserved(self, mention):
        # The candidate generator already matched these non-country words.
        found = country_gazetteer.detect_countries(mention)
        assert "Dominikana" in {country.name_pl for country in found}


class TestRussianFederationRegression:
    """Doc #11321: full official name must normalize without double counting."""

    @pytest.mark.parametrize("mention", ["Federacja Rosyjska", "Federacji Rosyjskiej"])
    def test_nominative_genitive_dative_and_locative(self, mention):
        assert country_gazetteer.canonical_country_name(mention) == "Rosja"
        assert [c.name_pl for c in country_gazetteer.detect_countries(mention)] == ["Rosja"]
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(mention)] == [("Rosja", 1)]

    def test_source_sentence(self):
        text = (
            "Działania te mają na celu wymuszenie na Federacji Rosyjskiej ustępstw korzystnych dla "
            "Europejczyków w rozwiązaniu konfliktu ukraińskiego."
        )
        assert [c.name_pl for c in country_gazetteer.detect_countries(text)].count("Rosja") == 1
        counts = {c.name_pl: n for c, n in country_gazetteer.count_country_mentions(text)}
        assert counts["Rosja"] == 1

    def test_separate_mentions_still_count(self):
        text = "Federacja Rosyjska, Rosja, rosyjskie, Federacji Rosyjskiej"
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(text)] == [("Rosja", 4)]

    def test_unrelated_federation_is_not_russia(self):
        assert country_gazetteer.canonical_country_name("Federacja Bośni") is None
        assert "Rosja" not in {c.name_pl for c in country_gazetteer.detect_countries("Federacja Bośni")}


class TestUnitedStatesFullNameRegression:
    """Doc #11326: full official name must normalize without double counting."""

    @pytest.mark.parametrize(
        "mention",
        [
            "Stany Zjednoczone Ameryki",
            "Stanów Zjednoczonych Ameryki",
            "Stanom Zjednoczonym Ameryki",
            "Stanami Zjednoczonymi Ameryki",
            "Stanach Zjednoczonych Ameryki",
        ],
    )
    def test_inflected_full_name(self, mention):
        assert country_gazetteer.canonical_country_name(mention) == "Stany Zjednoczone"
        assert [c.name_pl for c in country_gazetteer.detect_countries(mention)] == ["Stany Zjednoczone"]
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(mention)] == [("Stany Zjednoczone", 1)]

    def test_source_sentence(self):
        text = "…nie chcą udzielić pieniędzy i wsparcia niezbędnego Stanom Zjednoczonym Ameryki."
        # spaCy returns this complete span as orgName; it must normalize in full.
        assert country_gazetteer.canonical_country_name("Stanom Zjednoczonym Ameryki") == "Stany Zjednoczone"
        assert [c.name_pl for c in country_gazetteer.detect_countries(text)] == ["Stany Zjednoczone"]
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(text)] == [("Stany Zjednoczone", 1)]

    def test_separate_mentions_still_count(self):
        text = "Stany Zjednoczone Ameryki, USA, Stanach Zjednoczonych"
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(text)] == [("Stany Zjednoczone", 3)]

    @pytest.mark.parametrize("mention", ["Ameryki", "Ameryka", "Stany Ameryki"])
    def test_incomplete_name_is_not_a_country(self, mention):
        assert country_gazetteer.canonical_country_name(mention) is None


class TestNorwayAdjectiveRegression:
    """Doc #11355: Norway is mentioned only through adjectives."""

    def test_source_excerpts(self):
        text = (
            "… szefa norweskiej policji. "
            "… jednostka kontroli wewnętrznej norweskiej policji. "
            "… w marcowej rozmowie z norweską telewizją publiczną."
        )
        assert [c.name_pl for c in country_gazetteer.detect_countries(text)] == ["Norwegia"]
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(text)] == [("Norwegia", 3)]

    def test_oslo_alone(self):
        assert country_gazetteer.detect_countries("Oslo") == []
        assert country_gazetteer.count_country_mentions("Oslo") == []

    def test_inflected_noun(self):
        text = "w Norwegii"
        assert [c.name_pl for c in country_gazetteer.detect_countries(text)] == ["Norwegia"]
        assert [(c.name_pl, n) for c, n in country_gazetteer.count_country_mentions(text)] == [("Norwegia", 1)]


class TestStripCountryEdge:
    """doc #9394: NER merged "Al-Faszirze" (place) with "Emiraty" (country,
    start of the next glued-on clause) into one span because the source
    article was missing a comma/period between the two sentences."""

    def test_strips_trailing_country_leaves_place_remainder(self):
        assert country_gazetteer.strip_country_edge("Al-Faszirze Emiraty") == ("Al-Faszirze", "Zjednoczone Emiraty Arabskie")

    def test_strips_leading_country_leaves_place_remainder(self):
        assert country_gazetteer.strip_country_edge("Polska Kijów") == ("Kijów", "Polska")

    def test_prefers_longer_multiword_country_match(self):
        remainder, country = country_gazetteer.strip_country_edge("Chartum Zjednoczone Emiraty Arabskie")
        assert remainder == "Chartum"
        assert country == "Zjednoczone Emiraty Arabskie"

    def test_no_country_edge_returns_none(self):
        assert country_gazetteer.strip_country_edge("Cieśnina Ormuz") is None

    def test_single_word_returns_none(self):
        assert country_gazetteer.strip_country_edge("Emiraty") is None

    def test_whole_text_being_a_two_word_country_returns_none(self):
        """No valid split leaves a country on one side and something real on
        the other — not this function's job (place_verification._is_country()
        handles a bare country mention)."""
        assert country_gazetteer.strip_country_edge("Korea Północna") is None

    def test_strips_trailing_demonym_adjective_single_token(self):
        """doc #9394, chapter "Sprzeczne interesy": "...wizyty w Białym Domu
        saudyjski książę koronny..." is missing the comma after "Domu" — NER
        merged the place "Białym Domu" with the single-word demonym
        "saudyjski" (adjective for "Arabia Saudyjska", modifying the following
        "książę koronny", not itself a place mention). Arabia Saudyjska used
        to have only its two-token noun-phrase variant ("arabi* saudyjsk*"),
        so a lone "saudyjski" never fullmatched it and the edge was never
        found."""
        assert country_gazetteer.strip_country_edge("Białym Domu saudyjski") == ("Białym Domu", "Arabia Saudyjska")


class TestMentionSnippets:
    def test_returns_context_only_for_mentions_after_start(self):
        text = "Wstęp o Polsce. " + "x " * 50 + "Dalej mowa o Izraelu i jego sąsiadach."
        entries = country_gazetteer.detect_countries(text)
        later = country_gazetteer.mention_snippets(text, entries, start=40, width=10)
        assert "Polska" not in later
        assert "Izraelu" in later["Izrael"][0]

    def test_limits_snippets_per_country_and_keeps_original_text(self):
        text = "Ukraina. " * 10
        entries = country_gazetteer.detect_countries(text)
        later = country_gazetteer.mention_snippets(text, entries, per_country=2, width=5)
        assert len(later["Ukraina"]) == 2
