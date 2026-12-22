from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from library import search_terms

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture(autouse=True)
def template_session(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    session.scalar.return_value = None
    monkeypatch.setattr(search_terms.prompt_templates, "get_session", lambda: session)
    return session


def test_generate_search_terms_parses_deduplicates_and_limits(monkeypatch):
    monkeypatch.setattr(
        "library.ai.ai_ask",
        lambda *args, **kwargs: SimpleNamespace(
            response_text="NDA, audyt umowy\n- sprawdzenie NDA, NDA, analiza ryzyka, narzędzie prawne, za dużo",
        ),
    )
    monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "fake-model")

    terms, label = search_terms.generate_search_terms("treść", "tytuł")
    assert label == "search_terms_generation-builtin"
    assert terms == [
        "NDA", "audyt umowy", "sprawdzenie NDA", "analiza ryzyka", "narzędzie prawne", "za dużo",
    ]


def test_generate_search_terms_fails_softly(monkeypatch):
    monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "fake-model")
    monkeypatch.setattr("library.ai.ai_ask", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError()))
    assert search_terms.generate_search_terms("treść", "tytuł") == ([], "search_terms_generation-builtin")


@pytest.mark.parametrize(("title", "suffix"), [("Umowa NDA", ""), ("", "_untitled")])
def test_builtin_prompt_matches_the_pre_migration_bytes(monkeypatch, title, suffix):
    ask = MagicMock(return_value=SimpleNamespace(response_text="NDA"))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "fake-model")

    text = "Treść umowy."
    golden = (FIXTURES / f"search_terms_user_prompt{suffix}.txt").read_bytes()
    search_terms.generate_search_terms(text, title)
    assert ask.call_args.args[0].encode("utf-8") == golden
    assert ask.call_args.kwargs.get("system_prompt") is None
    assert ask.call_args.kwargs["prompt_version"] == "search_terms_generation-builtin"

    search_terms.generate_search_terms(text.ljust(5000, "ą") + "OBCIĘTE", title)
    assert ask.call_args.args[0].encode("utf-8") == golden + ("ą" * (5000 - len(text))).encode("utf-8")


@pytest.mark.parametrize("broken", [False, True])
def test_search_terms_use_the_active_prompt_or_fall_back(template_session, monkeypatch, broken):
    template_session.scalar.return_value = SimpleNamespace(
        id=1, variant="search_terms_generation", version=7, system_template=None,
        user_template="{{ unknown }}" if broken else "{{ title }}: {{ text }}",
    )
    ask = MagicMock(return_value=SimpleNamespace(response_text="audyt umowy"))
    monkeypatch.setattr("library.ai.ai_ask", ask)
    monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "fake-model")

    terms, label = search_terms.generate_search_terms("Treść umowy.", "Umowa NDA")

    assert terms == ["audyt umowy"]
    assert label == ask.call_args.kwargs["prompt_version"]
    if broken:
        assert label == "search_terms_generation-builtin"
        assert ask.call_args.args[0].encode("utf-8") == (FIXTURES / "search_terms_user_prompt.txt").read_bytes()
    else:
        assert label == "search_terms_generation-v7"
        assert ask.call_args.args[0] == "Umowa NDA: Treść umowy."
