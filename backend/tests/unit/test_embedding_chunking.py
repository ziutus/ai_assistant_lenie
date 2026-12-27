"""Unit tests for library.embedding_chunking."""

from unittest.mock import patch

import pytest

from library.embedding_chunking import (
    MAX_CHARS,
    MIN_FRAGMENT_CHARS,
    active_index_version,
    clean_text,
    fragments,
    fragments_per_part,
    split_sentences,
)
from library.lenie_markdown import md_remove_markdown, md_split_for_emb


def _sentence(i: int) -> str:
    return f"To jest zdanie numer {i} o sytuacji na rynku ropy naftowej w tym roku."


def _packed(text, **kwargs):
    return fragments(text, version=2, **kwargs)


class TestActiveVersion:
    @pytest.mark.parametrize("raw, expected", [
        (None, 1), ("", 1), ("1", 1), ("2", 2), (" 2 ", 2), ("3", 1), ("two", 1),
    ])
    def test_value_from_config(self, raw, expected):
        with patch("library.embedding_chunking.load_config") as load:
            load.return_value.get.return_value = raw
            assert active_index_version() == expected

    def test_unavailable_config_means_current_version(self):
        with patch("library.embedding_chunking.load_config", side_effect=SystemExit(1)):
            assert active_index_version() == 1


class TestLegacyVersion:
    def test_identical_to_the_previous_splitter(self):
        text = "# Tytuł\n\n" + "\n\n".join(" ".join([_sentence(i)] * 9) for i in range(5)) + "\n## Koniec\nkoniec"
        expected = [c for p in md_split_for_emb(text) if (c := md_remove_markdown(p).strip())]

        result = fragments(text, version=1, title="Ignorowany tytuł", topic="temat")

        assert [f.text for f in result] == expected
        assert [f.embed_text for f in result] == expected

    def test_unknown_version_is_an_error(self):
        with pytest.raises(ValueError):
            fragments("tekst", version=3)


class TestSentences:
    @pytest.mark.parametrize("text", [
        "Mówił prof. Kowalski o tym długo.",
        "Kupili m.in. Polskie i inne akcje.",
        "Zapłacili 5 tys. USD za usługę.",
        "To np. Niemcy i Francja.",
        "Generał J. Nowak przyjechał.",
        "Spotkanie przy ul. Długiej, ok. Godziny dziesiątej.",
    ])
    def test_abbreviations_and_initials_do_not_split(self, text):
        assert split_sentences(text) == [text]

    @pytest.mark.parametrize("text", [
        "Do połowy lat 90. minęło wiele czasu.",
        "To był 15. XX zjazd partii.",
        "1. Pierwszy punkt programu.",
    ])
    def test_ordinals_do_not_split(self, text):
        assert split_sentences(text) == [text]

    def test_punctuation_is_kept(self):
        assert split_sentences('I co dalej? Zobaczymy! "Nie wiem." Koniec...') == [
            "I co dalej?", "Zobaczymy!", '"Nie wiem."', "Koniec...",
        ]

    def test_a_year_ends_a_sentence(self):
        assert split_sentences("Stało się to w 1990. Potem przyszły zmiany.") == [
            "Stało się to w 1990.", "Potem przyszły zmiany.",
        ]


class TestCleaning:
    def test_links_images_markers_and_urls(self):
        text = ("![zdjęcie](https://x.pl/a.jpg) Zobacz [raport NATO](https://nato.int/a_(2020)) "
                "oraz [link3] [img1] https://example.com/x?a=1. Koniec link[2]:opis picture[1]: alt")

        cleaned = " ".join(clean_text(text).split())

        assert cleaned == "Zobacz raport NATO oraz . Koniec opis"

    def test_transcript_noise(self):
        assert " ".join(clean_text(">> [muzyka] Dzień **dobry** [Oklaski] państwu").split()) == "Dzień dobry państwu"

    def test_read_also_lines_are_removed_but_prose_stays(self):
        text = "Czytaj też: Rosja grozi\n**Zobacz także:** coś\nMożna czytać więcej o tym w raporcie."

        assert clean_text(text).split() == "Można czytać więcej o tym w raporcie.".split()


class TestPacking:
    def test_short_sentences_are_merged_and_no_text_is_lost(self):
        text = " ".join(_sentence(i) for i in range(100))

        result = _packed(text)

        assert " ".join(f.text for f in result) == text
        assert all(300 <= len(f.text) <= MAX_CHARS for f in result)

    def test_short_tail_joins_the_previous_fragment(self):
        text = " ".join(_sentence(i) for i in range(17)) + " " + _sentence(99)

        result = _packed(text)

        assert result[-1].text.endswith(_sentence(99))
        assert len(result[-1].text) >= 300

    def test_a_sentence_without_punctuation_is_cut_at_spaces(self):
        text = "słowo " * 2000

        result = _packed(text)

        assert all(len(f.text) <= MAX_CHARS for f in result)
        assert " ".join(f.text for f in result).split() == text.split()

    def test_wrapped_lines_are_one_sentence(self):
        text = "Pierwsza połowa zdania, które jest złamane\nw środku przez konwerter i kończy się tutaj."

        assert _packed(text)[0].text == text.replace("\n", " ")

    def test_fragments_below_the_minimum_are_skipped(self):
        assert _packed("kolejny temat") == []
        assert _packed("[muzyka] https://example.com/bardzo/dlugi/adres/ktory/nie/jest/trescia") == []
        assert len(_packed("x" * MIN_FRAGMENT_CHARS)) == 1


class TestHeadingsAndContext:
    def test_heading_goes_into_context_and_is_never_a_fragment(self):
        body = " ".join(_sentence(i) for i in range(10))
        text = f"## Ropa drożeje\n\n{body}"

        result = _packed(text, title="Tytuł dokumentu")

        assert len(result) == 1
        assert result[0].text == body
        assert result[0].embed_text == f"Tytuł dokumentu\nRopa drożeje\n\n{body}"

    def test_chunk_topic_wins_over_the_heading(self):
        body = " ".join(_sentence(i) for i in range(5))

        result = _packed(f"## Nagłówek\n{body}", title="Tytuł", topic="Temat chunka")

        assert result[0].embed_text.startswith("Tytuł\nTemat chunka\n\n")

    def test_without_context_the_embedded_text_is_the_stored_text(self):
        result = _packed(" ".join(_sentence(i) for i in range(3)))

        assert result[0].embed_text == result[0].text

    def test_heading_without_body_is_kept_with_the_next_section(self):
        body = " ".join(_sentence(i) for i in range(5))

        result = _packed(f"## Część pierwsza\n### Rozdział drugi\n{body}")

        assert "Część pierwsza — Rozdział drugi" in result[0].embed_text

    def test_small_section_is_merged_and_keeps_its_heading_readable(self):
        long = " ".join(_sentence(i) for i in range(8))
        text = f"## Pierwsza\n{long}\n## Krótka\nTylko jedno krótkie zdanie."

        result = _packed(text)

        assert len(result) == 1
        assert result[0].text.endswith("Krótka. Tylko jedno krótkie zdanie.")


class TestChunkBoundaries:
    def test_each_chunk_is_split_on_its_own(self):
        first = "Krótki pierwszy chunk, który ma ponad pięćdziesiąt znaków tekstu."
        second = "Drugi chunk dotyczy czegoś zupełnie innego i też ma swoją długość."

        result = [f.text for chunk in (first, second) for f in _packed(chunk)]

        assert result == [first, second]


class TestHeadingsOnlyDocument:
    NOTE = ("## Narzędzia do automatyzacji domowej sieci\nhttps://example.com/a\n\n"
            "## Konfiguracja routera i punktów dostępowych\nhttps://example.com/b\n")

    def test_headings_are_kept_when_nothing_else_survives(self):
        assert fragments(self.NOTE, version=2) == []

        [only] = fragments(self.NOTE, version=2, title="Sieć", keep_headings=True)

        assert only.text == "Narzędzia do automatyzacji domowej sieci\nKonfiguracja routera i punktów dostępowych"
        assert only.embed_text == "Sieć\n\n" + only.text

    def test_short_junk_still_yields_nothing(self):
        assert fragments("## Linki\nhttps://example.com/a", version=2, keep_headings=True) == []

    def test_a_document_with_a_fragment_is_not_changed(self):
        text = "## Pusty nagłówek na końcu nie wchodzi\n\n" + "Zdanie o rynku ropy i gazu w Europie. " * 3
        text += "\n## Nagłówek bez treści, który jest pomijany\n"

        assert fragments(text, version=2, keep_headings=True) == fragments(text, version=2)

    def test_headings_only_part_of_a_document_with_text_stays_empty(self):
        prose = "Zdanie o rynku ropy i gazu w Europie. " * 3

        kept, dropped = fragments_per_part([(prose, None), (self.NOTE, None)], version=2)
        [alone] = fragments_per_part([(self.NOTE, None)], version=2)

        assert kept and dropped == []
        assert len(alone) == 1
