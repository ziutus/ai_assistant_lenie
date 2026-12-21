"""Regression coverage for missed organization mentions in document #11355."""

from collections import Counter
from unittest.mock import MagicMock, patch

import pytest

from library import entity_service, organization_mention_gazetteer


ROYAL_COURT = "Dwór królewski Norwegii"
ARTICLE_TEXT = (
    "Według ustaleń stacji NRK Mette-Marit przebywała w Oslo. "
    "Dwór królewski przedstawił inną wersję: o ochronę prywatności rodziny zabiegał ówczesny król Harald V. "
    "Po wydaniu tej opinii dwór królewski wezwał na spotkanie komendanta policji w Oslo oraz szefa norweskiej policji."
)
SPANISH_TEXT = "Sprawę opisał dwór królewski w Madrycie."


def test_finds_both_mentions_in_the_norwegian_article():
    assert organization_mention_gazetteer.detect_org_mentions(ARTICLE_TEXT) == {
        ROYAL_COURT: Counter({"Dwór królewski": 1, "dwór królewski": 1}),
    }


@pytest.mark.parametrize("text", [
    SPANISH_TEXT,
    "Dwór królewski w Madrycie odwiedził mieszkańców Poslo.",
    "Dwór królewski w Madrycie. " + "x" * 1500 + " Oslo.",
    "Norwegia. Poddwór królewski i dwór królewskii.",
    "Norwegia. Dworu królewskiemu i dwór królewskich.",
])
def test_requires_nearby_norway_context_and_whole_inflected_forms(text):
    assert organization_mention_gazetteer.detect_org_mentions(text) == {}


def test_matches_closed_paradigm_and_preserves_surfaces():
    surfaces = ["Dwór królewski", "dworu królewskiego", "dworowi królewskiemu",
                "dwor krolewski", "dworem królewskim", "dworze królewskim"]
    text = "Norwegii dotyczyły wyrażenia: " + ", ".join(surfaces) + "."
    assert organization_mention_gazetteer.detect_org_mentions(text) == {ROYAL_COURT: Counter(surfaces)}


@pytest.mark.parametrize("text", [
    "Oslo" + " " * 1500 + "dwór królewski",
    "dwór królewski" + " " * 1500 + "Oslo",
])
def test_accepts_context_at_the_window_boundary(text):
    assert organization_mention_gazetteer.detect_org_mentions(text) == {
        ROYAL_COURT: Counter({"dwór królewski": 1}),
    }


def test_skips_only_as_many_mentions_as_spacy_reported():
    raw = [{"text": "DWÓR KRÓLEWSKI", "label": "orgName", "lemma": ROYAL_COURT}]
    assert organization_mention_gazetteer.detect_org_mentions(ARTICLE_TEXT, raw) == {
        ROYAL_COURT: Counter({"dwór królewski": 1}),
    }
    assert organization_mention_gazetteer.detect_org_mentions("Oslo. Dwór królewski.", raw) == {}


class TestOrgMentionSupplement:
    def test_refresh_adds_both_mentions_after_aggregation(self):
        session = MagicMock()
        session.get.return_value = None
        raw = [{"text": "policji", "label": "orgName", "lemma": "policja"}]
        organization = MagicMock(id=7, canonical_name=ROYAL_COURT)
        with (
            patch.object(entity_service, "extract_entities", return_value=raw),
            patch.object(entity_service, "resolve_or_create", return_value=(organization, "canonical_matched")),
        ):
            rows = entity_service.refresh_document_entities(session, 11355, ARTICLE_TEXT)

        [royal_court] = [row for row in rows if row.entity_text == ROYAL_COURT]
        assert royal_court.entity_type == "orgName"
        assert royal_court.mention_count == 2
        # Registry merging keeps one spelling for variants differing only in case.
        assert [variant.casefold() for variant in royal_court.variants] == ["dwór królewski"]

    def test_creates_group_with_both_article_surfaces(self):
        groups = {}
        entity_service._add_org_mentions(groups, ARTICLE_TEXT, [])

        assert groups == {("orgName", ROYAL_COURT): {
            "count": 2, "variants": ["Dwór królewski", "dwór królewski"], "raw_lemmas": [ROYAL_COURT],
        }}

    def test_extends_case_insensitive_org_group_with_unique_surfaces(self):
        key = ("orgName", ROYAL_COURT.lower())
        groups = {key: {"count": 3, "variants": ["Dwór królewski"], "raw_lemmas": [ROYAL_COURT]}}
        entity_service._add_org_mentions(groups, ARTICLE_TEXT, [])

        assert groups == {key: {
            "count": 5, "variants": ["Dwór królewski", "dwór królewski"], "raw_lemmas": [ROYAL_COURT],
        }}

    def test_leaves_groups_alone_without_norway_context(self):
        key = ("orgName", "Dwór królewski Hiszpanii")
        groups = {key: {"count": 1, "variants": ["dwór królewski w Madrycie"]}}
        entity_service._add_org_mentions(groups, SPANISH_TEXT, [])

        assert groups == {key: {"count": 1, "variants": ["dwór królewski w Madrycie"]}}
