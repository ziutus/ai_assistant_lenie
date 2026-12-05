"""Deterministic source retention when the model omits citations."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from library.entity_research import MAX_DESCRIPTION_CHARS, draft_description


def draft(answer, source):
    with patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text=answer)), patch(
        "library.article_tagging._tagging_model", return_value="model"
    ):
        return draft_description("persName", "Mariam Baszkirowa", source)


def test_restore_real_source_link():
    url = "https://gov39.ru/vlast/government/bashkirova-mariam-aleksandrovna/"
    source = f"informuje oficjalny portal [Rządu Obwodu Kaliningradzkiego]({url})."
    assert draft("Rzeczniczka prasowa.", source) == f"Rzeczniczka prasowa.\n\nŹródła:\n{url}"


@pytest.mark.parametrize("source,urls", [
    ("[A](https://example.org/a). http://example.org/b, https://example.org/a!",
     ["https://example.org/a", "http://example.org/b"]),
    ("[Wiki](https://pl.wikipedia.org/wiki/Jan_(polityk)). https://pl.wikipedia.org/wiki/A_(B_(C));",
     ["https://pl.wikipedia.org/wiki/Jan_(polityk)", "https://pl.wikipedia.org/wiki/A_(B_(C))"]),
    ('„https://example.org/a”, <https://example.org/b> "https://example.org/c"',
     ["https://example.org/a", "https://example.org/b", "https://example.org/c"]),
    ("https://example.org/a?... https://example.org/b: https://example.org/c…",
     ["https://example.org/a", "https://example.org/b", "https://example.org/c"]),
    ("https://example.org/?a=1&b=2#section", ["https://example.org/?a=1&b=2#section"]),
])
def test_source_url_extraction(source, urls):
    assert draft("Opis.", source) == "Opis.\n\nŹródła:\n" + "\n".join(urls)


@pytest.mark.parametrize("answer", [None, "", "  ", "BRAK", " brak\n"])
def test_no_description_stays_none(answer):
    assert draft(answer, "https://example.org/a") is None


@pytest.mark.parametrize("answer", ["Opis. https://example.org/a.", "Opis. [źródło](https://example.org/a)."])
def test_existing_url_is_not_repeated(answer):
    assert draft(answer, "https://example.org/a https://example.org/b") == answer + "\n\nŹródła:\nhttps://example.org/b"
    assert draft(answer, "https://example.org/a") == answer


def test_url_prefix_does_not_count_as_present():
    answer = "Opis. https://example.org/abc"
    assert draft(answer, "https://example.org/a") == answer + "\n\nŹródła:\nhttps://example.org/a"


def test_without_source_urls():
    assert draft("Opis.", "Materiał bez odnośników. ftp://example.org/a") == "Opis."


@pytest.mark.parametrize("remaining", [0, 1, -1])
def test_source_block_respects_exact_limit(remaining):
    url = "https://example.org/a"
    addition = f"\n\nŹródła:\n{url}"
    answer = "ą" * (MAX_DESCRIPTION_CHARS - len(addition) + remaining)
    result = draft(answer, url)
    assert result == (answer if remaining > 0 else answer + addition)
    assert len(result) <= MAX_DESCRIPTION_CHARS


def test_skip_long_link_and_continue_with_shorter_links():
    urls = ["https://example.org/" + "a" * 100, "https://example.org/b", "https://example.org/c"]
    addition = "\n\nŹródła:\n" + "\n".join(urls[1:])
    answer = "ą" * (MAX_DESCRIPTION_CHARS - len(addition))
    assert draft(answer, " ".join(urls)) == answer + addition


def test_already_long_description_does_not_grow():
    answer = "ą" * (MAX_DESCRIPTION_CHARS + 1)
    assert draft(answer, "https://example.org/a") == answer
