"""Capitals judged per mention: government vs city (document 11334)."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library.capital_metonymy import apply_capital_metonymy, find_mentions, rule_sense
from library.db.models import DocumentEntity, DocumentOrganization, Organization
from library.entity_service import filter_entities_to_text, merge_document_entities

TEXT = (
    "## Rozmowy\n"
    "W tle rozmów Moskwy z Waszyngtonem znalazła się również niezapowiedziana podróż dyrektora FBI do Rosji. "
    "Spotkanie odbyło się w Moskwie. Zełenski zarzucił Waszyngtonowi, że zwleka."
)


@pytest.mark.parametrize("name, before, form, expected", [
    ("Moskwa", "W tle rozmów ", "Moskwy", "wladze"),
    ("Waszyngton", "W tle rozmów Moskwy z ", "Waszyngtonem", "wladze"),
    ("Waszyngton", "tydzień napięć między Kijowem i ", "Waszyngtonem", "wladze"),
    ("Kijów", "tydzień napięć między ", "Kijowem", "wladze"),
    ("Moskwa", "Spotkanie odbyło się w ", "Moskwie", "miejsce"),
    ("Moskwa", "drony pojawiły się nad ", "Moskwą", "miejsce"),
    ("Moskwa", "rozmowy w ", "Moskwie", "miejsce"),
    ("Moskwa", "przedmieścia ", "Moskwy", "miejsce"),
    ("Kijów", "Władze ", "Kijowa", "miejsce"),
    ("Londyn", "negocjacje z Paryżem i ", "Londynem", "wladze"),
    ("Paryż", "negocjacje z ", "Paryżem", "wladze"),
    ("Kijów", "i o odpowiedź teraz ", "Kijowa", None),
    ("Waszyngton", "zarzucił ", "Waszyngtonowi", None),
    ("Moskwa", "presja na ", "Moskwę", None),
])
def test_syntax_rules(name, before, form, expected):
    assert rule_sense(name, before, form) == expected


def test_ships_and_longer_names_are_not_mentions():
    text = "Zatonął krążownik Moskwa. Bank Moskwa Invest upadł. Potem Moskwa milczała."
    mentions = find_mentions(text, "Moskwa", ["Bank Moskwa Invest"])
    assert [m["context"] for m in mentions] == ["Potem [[Moskwa]] milczała"]


class FakeSession:
    """The few session calls the step makes; variants is a PostgreSQL ARRAY, so no SQLite."""

    def __init__(self):
        self.objects = []
        self.next_id = 0

    def add(self, obj):
        self.objects.append(obj)

    def delete(self, obj):
        self.objects.remove(obj)

    def flush(self):
        for obj in self.objects:
            if obj.id is None:
                self.next_id += 1
                obj.id = self.next_id

    def of(self, model):
        return [obj for obj in self.objects if isinstance(obj, model)]

    def scalars(self, statement):
        rows = self.of(statement.column_descriptions[0]["entity"])
        return SimpleNamespace(all=lambda: rows)


@pytest.fixture
def session():
    return FakeSession()


def _row(session, entity_type, text, variants, source="ner"):
    row = DocumentEntity(document_id=11334, entity_type=entity_type, entity_text=text,
                         variants=variants, mention_count=1, source=source)
    session.add(row)
    session.flush()
    return row


def _resolve(session, name, variants):
    organization = next((o for o in session.of(Organization) if o.canonical_name == name), None)
    if organization is None:
        organization = Organization(canonical_name=name)
        session.add(organization)
        session.flush()
    return organization, "exact"


def _apply(session, rows, model_answer="wladze"):
    response = SimpleNamespace(response_text=f'{{"odpowiedz": "{model_answer}"}}')
    with patch("library.capital_metonymy.load_config", return_value={}), \
            patch("library.ai.ai_ask", return_value=response) as ask, \
            patch("library.organization_registry.resolve_or_create", side_effect=_resolve):
        result = apply_capital_metonymy(session, 11334, rows, TEXT, MagicMock(byline=None), [])
    return result, ask


def test_mixed_senses_keep_two_rows_with_their_own_mentions(session):
    rows = [_row(session, "placeName", "Moskwa", ["Moskwy", "Moskwie"])]
    result, ask = _apply(session, rows)

    by_type = {row.entity_type: row for row in result}
    assert [m["form"] for m in by_type["placeName"].scoped_mentions] == ["Moskwie"]
    assert [m["form"] for m in by_type["orgName"].scoped_mentions] == ["Moskwy"]
    assert all(row.mention_count == 0 and row.variants == [] for row in result)
    assert session.of(DocumentOrganization)[0].document_entity_id == by_type["orgName"].id
    ask.assert_not_called()  # both settled by syntax

    grouped = {row.entity_type: [{"text": "Moskwa", "variants": [], "scoped_mentions": row.scoped_mentions}]
               for row in result}
    counted = filter_entities_to_text(grouped, TEXT)
    assert {kind: items[0]["count"] for kind, items in counted.items()} == {"placeName": 1, "orgName": 1}


def test_one_sense_leaves_one_ordinary_row(session):
    rows = [_row(session, "placeName", "Waszyngton", ["Waszyngtonem"]),
            _row(session, "orgName", "Waszyngton", ["Waszyngtonowi"])]
    result, ask = _apply(session, rows)

    [row] = result
    assert (row.entity_type, row.mention_count, row.scoped_mentions) == ("orgName", 2, None)
    assert row.variants == ["Waszyngtonem", "Waszyngtonowi"]
    assert ask.call_count == 1  # only the dative is left to the model
    assert len(session.of(DocumentEntity)) == 1


@pytest.mark.parametrize("answer", ["nie wiem", ""])
def test_unusable_model_answer_changes_nothing(session, answer):
    rows = [_row(session, "placeName", "Waszyngton", ["Waszyngtonem"])]
    result, _ = _apply(session, rows, model_answer=answer)
    assert [(r.entity_type, r.mention_count, r.scoped_mentions) for r in result] == [("placeName", 1, None)]


def test_manual_row_blocks_the_name(session):
    rows = [_row(session, "placeName", "Moskwa", ["Moskwy"], source="manual")]
    result, ask = _apply(session, rows)
    assert result == rows and rows[0].mention_count == 1
    ask.assert_not_called()


def test_organization_merge_keeps_split_mentions():
    mention = {"form": "Moskwy", "quote": "rozmów Moskwy z", "exclusive": True}
    source = DocumentEntity(entity_type="orgName", entity_text="Moskwa", variants=[], mention_count=0,
                            scoped_mentions=[mention])
    target = DocumentEntity(entity_type="orgName", entity_text="Kreml", variants=[], mention_count=1)
    merge_document_entities(source, target)
    assert target.scoped_mentions == [mention]


def test_broken_lemma_row_is_not_counted_beside_the_capital(session):
    """Doc 11443: spaCy named the group of "Kijowem" after the lemma "Kijoew"."""
    rows = [_row(session, "placeName", "Kijoew", ["Kijowem"]),
            _row(session, "placeName", "Kijów", ["Kijowie"])]
    with patch("library.capital_metonymy.load_config", return_value={}), \
            patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text='{"odpowiedz": "wladze"}')), \
            patch("library.organization_registry.resolve_or_create", side_effect=_resolve):
        result = apply_capital_metonymy(session, 11443, rows, "Byłem w Kijowie. Współpraca z Kijowem trwa.",
                                        MagicMock(byline=None), [])
    assert sorted((row.entity_type, row.entity_text) for row in result) == [("orgName", "Kijów"),
                                                                           ("placeName", "Kijów")]


def test_lone_broken_lemma_row_takes_the_capital_name(session):
    rows = [_row(session, "placeName", "Kijoew", ["Kijowem"])]
    result, _ = _apply_text(session, rows, "Stali pod Kijowem.")
    assert [(row.entity_type, row.entity_text, row.mention_count) for row in result] == [("placeName", "Kijów", 1)]


def _apply_text(session, rows, text):
    with patch("library.capital_metonymy.load_config", return_value={}), \
            patch("library.ai.ai_ask") as ask:
        return apply_capital_metonymy(session, 11443, rows, text, MagicMock(byline=None), []), ask
