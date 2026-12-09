"""Unit tests for library.article_tagging — LLM thematic tagging and country extraction.

ai_ask is monkeypatched — no real LLM calls.
"""

from types import SimpleNamespace

import pytest

from library import article_tagging


def _fake_ai(response_text, calls=None):
    """Zwraca podróbkę ai_ask, opcjonalnie rejestrującą wywołania w `calls`."""
    def fake(prompt, model, temperature=0.7, max_token_count=4096, top_p=0.9, **kwargs):
        if calls is not None:
            calls.append({"prompt": prompt, "model": model})
        return SimpleNamespace(response_text=response_text)
    return fake


@pytest.fixture
def fixed_model(monkeypatch):
    """Nie czytaj configa w testach — stały model."""
    monkeypatch.setattr(article_tagging, "_tagging_model", lambda: "fake-model")


@pytest.mark.usefixtures("fixed_model")
class TestTagArticle:
    def test_keeps_only_known_thematic_tags(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Geopolityka, wojsko, kosmici"))
        tags = article_tagging.tag_article_with_llm("treść artykułu", "tytuł")
        assert tags == ["geopolityka", "wojsko"]

    def test_empty_response_returns_empty_list(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai(""))
        assert article_tagging.tag_article_with_llm("treść", "tytuł") == []

    def test_llm_error_returns_empty_list(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("API down")
        monkeypatch.setattr("library.ai.ai_ask", boom)
        assert article_tagging.tag_article_with_llm("treść", "tytuł") == []

    def test_uses_configured_model(self, monkeypatch):
        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("wojsko", calls))
        article_tagging.tag_article_with_llm("treść", "tytuł")
        assert calls[0]["model"] == "fake-model"

    def test_text_truncated_in_prompt(self, monkeypatch):
        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("", calls))
        article_tagging.tag_article_with_llm("x" * 10000, "tytuł")
        # Do promptu trafia maksymalnie 3000 znaków treści
        assert "x" * 3001 not in calls[0]["prompt"]


@pytest.mark.usefixtures("fixed_model")
class TestConfirmPlaces:
    def test_returns_subset_matching_candidates(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Cieśnina Ormuz, Wyspa Spoza Listy"))
        result = article_tagging.confirm_places_with_llm(
            "treść", "tytuł", ["Cieśnina Ormuz", "Kijów"])
        assert result == ["Cieśnina Ormuz"]

    def test_case_insensitive_matching(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("kijów"))
        assert article_tagging.confirm_places_with_llm("treść", "tytuł", ["Kijów"]) == ["Kijów"]

    def test_empty_candidates_skip_llm(self, monkeypatch):
        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("", calls))
        assert article_tagging.confirm_places_with_llm("treść", "tytuł", []) == []
        assert calls == []

    def test_llm_error_returns_empty_list(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("API down")
        monkeypatch.setattr("library.ai.ai_ask", boom)
        assert article_tagging.confirm_places_with_llm("treść", "tytuł", ["Kijów"]) == []


@pytest.mark.usefixtures("fixed_model")
class TestPersonDateContext:
    @pytest.mark.parametrize("dated", [True, False])
    def test_life_years_and_temporal_instructions_only_with_reference_date(self, monkeypatch, dated):
        from datetime import date

        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Q6218580", calls))
        candidates = [
            {"qid": "Q6218580", "label": "John Alexander Hammerton", "description": "dziennikarz",
             "birth_year": 1871, "death_year": 1949},
            {"qid": "Q1", "label": "Jan Kowalski", "description": "polityk", "birth_year": 1960},
            {"qid": "Q2", "label": "Jan Nowak", "description": "", "death_year": 1940},
            {"qid": "Q3", "label": "Jan Nieznany", "description": ""},
        ]
        result = article_tagging.confirm_person_with_llm(
            "John Tun", "Historia", "John Tun", candidates,
            reference_date=date(2026, 12, 9) if dated else None,
        )
        assert result == "Q6218580"  # A historical candidate is never hard-filtered.
        prompt = calls[0]["prompt"]
        if dated:
            assert "DATA DOKUMENTU: 2026" in prompt
            assert "John Alexander Hammerton (1871-1949)" in prompt
            assert "Jan Kowalski (ur. 1960)" in prompt
            assert "Jan Nowak (zm. 1940)" in prompt
            assert "Jan Nieznany — brak opisu" in prompt
            assert "historycznej roli" in prompt
            assert "BIEŻĄCĄ funkcję" in prompt
            assert "automatyczną transkrypcję" in prompt
        else:
            listing = "\n".join(f"{c['qid']}: {c['label']} — {c['description'] or 'brak opisu'}" for c in candidates)
            assert prompt == (
                'Poniżej są fragmenty artykułu wokół wzmianek osoby "John Tun".\n'
                "Z listy kandydatów wybierz tego, o którym faktycznie mowa w artykule.\n\n"
                f"Kandydaci:\n{listing}\n\n"
                "Zwróć TYLKO identyfikator wybranego kandydata (np. Q946), bez wyjaśnień.\n"
                "Jeśli żaden kandydat nie pasuje do kontekstu artykułu, zwróć NONE.\n\n"
                "TYTUŁ: Historia\n\nFRAGMENTY:\nJohn Tun"
            )


class TestMentionSnippets:
    def test_extracts_context_around_mention(self):
        text = "A" * 5000 + " Prezydent Macron ogłosił nowy plan. " + "B" * 5000
        snippet = article_tagging._mention_snippets(text, "Macron")
        assert "Macron ogłosił nowy plan" in snippet
        assert len(snippet) < 600

    def test_matches_inflected_variant_by_prefix(self):
        text = "X" * 4000 + " Rozmowa o Macronie i jego rządzie. " + "Y" * 4000
        assert "Macronie" in article_tagging._mention_snippets(text, "Macron")

    def test_missing_mention_returns_empty(self):
        assert article_tagging._mention_snippets("zwykły tekst", "Macron") == ""


@pytest.mark.usefixtures("fixed_model")
class TestConfirmPerson:
    CANDIDATES = [
        {"qid": "Q946", "label": "Donald Tusk", "description": "polski polityk"},
        {"qid": "Q17278182", "label": "Donald Tusk", "description": "ojciec Donalda Tuska"},
    ]

    def test_returns_selected_qid(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Q946"))
        assert article_tagging.confirm_person_with_llm("treść", "tytuł", "Tusk", self.CANDIDATES) == "Q946"

    def test_none_response_returns_none(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("NONE"))
        assert article_tagging.confirm_person_with_llm("treść", "tytuł", "Tusk", self.CANDIDATES) is None

    def test_qid_outside_candidates_rejected(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Q12345"))
        assert article_tagging.confirm_person_with_llm("treść", "tytuł", "Tusk", self.CANDIDATES) is None

    def test_empty_candidates_skip_llm(self, monkeypatch):
        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("", calls))
        assert article_tagging.confirm_person_with_llm("treść", "tytuł", "Tusk", []) is None
        assert calls == []

    def test_llm_error_returns_none(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("API down")
        monkeypatch.setattr("library.ai.ai_ask", boom)
        assert article_tagging.confirm_person_with_llm("treść", "tytuł", "Tusk", self.CANDIDATES) is None


@pytest.mark.usefixtures("fixed_model")
class TestExtractCountries:
    def test_countries_get_kraj_prefix(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("polska, korea północna"))
        countries = article_tagging.extract_countries_with_llm("treść", "tytuł")
        assert countries == ["kraj-polska", "kraj-korea-północna"]

    def test_invalid_items_filtered_out(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("polska, usa123, , !@#"))
        countries = article_tagging.extract_countries_with_llm("treść", "tytuł")
        assert countries == ["kraj-polska"]

    def test_empty_response_returns_empty_list(self, monkeypatch):
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("   "))
        assert article_tagging.extract_countries_with_llm("treść", "tytuł") == []

    def test_llm_error_returns_empty_list(self, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("API down")
        monkeypatch.setattr("library.ai.ai_ask", boom)
        assert article_tagging.extract_countries_with_llm("treść", "tytuł") == []


@pytest.mark.usefixtures("fixed_model")
class TestExtractCountriesHybrid:
    def test_no_candidates_skips_llm_call(self, monkeypatch):
        pytest.importorskip("unidecode")
        calls = []
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("polska", calls))
        result = article_tagging.extract_countries_hybrid("tekst bez żadnego kraju", "tytuł")
        assert result == []
        assert calls == []

    def test_llm_confirms_subset_of_candidates(self, monkeypatch):
        pytest.importorskip("unidecode")
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Polska"))
        result = article_tagging.extract_countries_hybrid(
            "Polska i Niemcy podpisały umowę, ale artykuł skupia się na Polsce.", "tytuł"
        )
        assert result == ["kraj-polska"]

    def test_llm_response_outside_candidates_is_ignored(self, monkeypatch):
        pytest.importorskip("unidecode")
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("Hiszpania"))
        result = article_tagging.extract_countries_hybrid("Polska ogłosiła nowy program.", "tytuł")
        assert result == []

    def test_empty_llm_response_returns_empty_list(self, monkeypatch):
        pytest.importorskip("unidecode")
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai(""))
        result = article_tagging.extract_countries_hybrid("Polska ogłosiła nowy program.", "tytuł")
        assert result == []

    def test_llm_error_returns_empty_list(self, monkeypatch):
        pytest.importorskip("unidecode")

        def boom(*args, **kwargs):
            raise RuntimeError("API down")

        monkeypatch.setattr("library.ai.ai_ask", boom)
        result = article_tagging.extract_countries_hybrid("Polska ogłosiła nowy program.", "tytuł")
        assert result == []


class TestConstants:
    def test_country_triggers_are_subset_of_thematic_tags(self):
        assert article_tagging.COUNTRY_TAG_TRIGGERS <= set(article_tagging.THEMATIC_TAGS)

    def test_default_model_used_when_config_empty(self, monkeypatch):
        pytest.importorskip("unified_config_loader")
        monkeypatch.setattr("library.config_loader.load_config", lambda: {})
        assert article_tagging._tagging_model() == article_tagging.DEFAULT_TAGGING_MODEL

    def test_model_read_from_config(self, monkeypatch):
        pytest.importorskip("unified_config_loader")
        monkeypatch.setattr("library.config_loader.load_config", lambda: {"TAGGING_MODEL": "gpt-4o-mini"})
        assert article_tagging._tagging_model() == "gpt-4o-mini"


@pytest.mark.usefixtures("fixed_model")
class TestCountryDetectionAudit:
    def test_haiti_regression_11237(self, monkeypatch):
        text = (
            "Salvador walczy na Haiti. Otóż no dwa tygodnie temu doszło, jak państwo być może pamiętacie. "
            "Salvador wysłał do Haiti ponad 2500 żołnierzy i komandosów, którzy patrolują teraz ulicę Stolicy. "
            "Gangi kontrolują około 90% Port-au-Prince i kluczowe arterie komunikacyjne. "
            "Haiti potrzebuje pomocy. Haiti walczy z gangami. Haiti czeka na wsparcie. Kolumbia komentuje."
        )
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai(""))
        assert "kraj-haiti" in article_tagging.extract_countries_hybrid(text, "")

    def test_all_above_threshold_skips_llm(self, monkeypatch):
        calls, audit = [], {}
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai("", calls))
        assert article_tagging.extract_countries_hybrid("Haiti. " * 5, "", audit) == ["kraj-haiti"]
        assert calls == []
        assert audit["llm"]["called"] is False
        assert audit["decisions"][0]["decision"] == "auto_threshold"

    @pytest.mark.parametrize("raw,decision", [("  Mars, Wenus\n", "llm_rejected"),
                                              ("  Polska, Polska\n", "llm_confirmed"), ("", "llm_rejected")])
    def test_boundary_and_raw_response(self, monkeypatch, raw, decision):
        audit = {}
        monkeypatch.setattr("library.ai.ai_ask", lambda *a, **kw: SimpleNamespace(
            response_text=raw, usage=SimpleNamespace(usage_log_id=123)))
        text = "Haiti. " * 5 + "Polska. " * 4
        tags = article_tagging.extract_countries_hybrid(text, "", audit)
        assert tags[0] == "kraj-haiti"
        assert len(tags) == len(set(tags))
        assert audit["llm"]["response"] == raw
        assert audit["llm"]["usage_log_id"] == 123
        assert "Kandydaci: Polska\n" in audit["llm"]["prompt"]
        assert audit["text_chars"] == len(text)
        assert [(d["mention_count"], d["decision"]) for d in audit["decisions"]] == [
            (5, "auto_threshold"), (4, decision)]
        assert all(d["snippets"] for d in audit["decisions"])

    def test_failure_retains_threshold_country(self, monkeypatch):
        def boom(*a, **kw):
            raise RuntimeError("offline")
        monkeypatch.setattr("library.ai.ai_ask", boom)
        audit = {}
        assert article_tagging.extract_countries_hybrid("Haiti. " * 5 + "Polska.", "", audit) == ["kraj-haiti"]
        assert audit["llm"]["error"] == "offline"
        assert audit["llm"]["called"] is True
        assert audit["decisions"][1]["decision"] == "llm_error"

    def test_abbreviations_have_one_decision_per_country(self, monkeypatch):
        monkeypatch.setattr("library.country_abbreviations.confirmed_country_abbreviations",
                            lambda *a: {"DRK": {"country": "Demokratyczna Republika Konga", "count": 2}})
        monkeypatch.setattr("library.ai.ai_ask", _fake_ai(""))
        audit = {}
        tags = article_tagging.extract_countries_hybrid("DRK i DRK.", "", audit)
        assert len(tags) == 1
        assert len(audit["decisions"]) == 1
        assert audit["decisions"][0]["decision"] == "abbreviation_confirmed"
        assert audit["decisions"][0]["mention_count"] == 2
