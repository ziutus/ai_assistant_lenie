"""Registry detection and reader vetoes, with real unique keys in in-memory SQLite."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import JSON, Integer, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from library import concept_detection as detection, concept_service
from library.db.engine import Base
from library.db.models import Concept, ConceptAlias, ConceptMentionLink, DocumentEntity, EntityReviewDecision, NerExclusion
from tests.unit.geo_sqlite_support import make_engine


class StubBase(DeclarativeBase):
    pass


class StubDocument(StubBase):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String, default="Example")
    byline: Mapped[str] = mapped_column(String, default="Author")
    text: Mapped[str] = mapped_column(String, default="koalangu")
    text_md: Mapped[str | None] = mapped_column(String)


@pytest.fixture
def session(monkeypatch):
    engine = make_engine()
    for column in (DocumentEntity.variants, DocumentEntity.scoped_mentions, EntityReviewDecision.details):
        monkeypatch.setattr(column.property.columns[0], "type", JSON())
    StubBase.metadata.create_all(engine)
    Base.metadata.create_all(engine, tables=[model.__table__ for model in (
        Concept, ConceptAlias, ConceptMentionLink, DocumentEntity, EntityReviewDecision, NerExclusion,
    )])
    monkeypatch.setattr(detection, "Document", StubDocument)
    monkeypatch.setattr(concept_service, "Document", StubDocument)
    with sessionmaker(bind=engine)() as session:
        session.add(StubDocument(id=1))
        concept_service.create_concept(session, name="Koalang", aliases=["Język koali"])
        session.commit()
        yield session
    engine.dispose()


def concept(name, aliases=(), cid=1):
    return SimpleNamespace(id=cid, name=name, aliases=[SimpleNamespace(alias=value) for value in aliases])


@pytest.mark.parametrize("surface", ["koalang", "koalangu", "koalangiem", "koalangi", "koalangów", "koalangami",
                                     "koalangach", "koalangom", "koalangowi", "KOALANGU"])
def test_closed_endings(surface):
    assert detection.find_concept_mentions(surface, [concept("Koalang")])[0].surfaces == [surface]


@pytest.mark.parametrize("surface", ["koalangowy", "koalangopodobny", "xkoalang", "koalang_", "koalang123"])
def test_no_derived_or_partial_words(surface):
    assert not detection.find_concept_mentions(surface, [concept("Koalang")])


def test_locative_of_a_masculine_noun():
    assert detection.find_concept_mentions("o komunizmie", [concept("Komunizm")])[0].surfaces == ["komunizmie"]


@pytest.mark.parametrize("text,surface", [
    ("ochrony rodziny królewskiej", "rodziny królewskiej"),
    ("w rodzinie królewskiej", "rodzinie królewskiej"),
    ("rodzinę królewską", "rodzinę królewską"),
    ("Rodzina królewska", "Rodzina królewska"),
])
def test_royal_family_inflection_without_aliases(text, surface):
    match, = detection.find_concept_mentions(text, [concept("Rodzina królewska")])
    assert match.surfaces == [surface]


@pytest.mark.parametrize("text", ["rodziny ministerialnej", "rodzinej królewskiej"])
def test_royal_family_rejects_unrelated_or_invalid_forms(text):
    assert not detection.find_concept_mentions(text, [concept("Rodzina królewska")])


def test_feminine_adjective_with_regular_ej_ending():
    match, = detection.find_concept_mentions("w rodzinie patriarchalnej", [concept("Rodzina patriarchalna")])
    assert match.surfaces == ["rodzinie patriarchalnej"]


def test_multiword_alias_short_words_acronyms_and_overlap():
    concepts = [concept("Ciemne oświecenie", ["Dark Enlightenment"]), concept("oświecenie", cid=2),
                concept("ABC", cid=3), concept("Test", cid=4)]
    found = detection.find_concept_mentions(
        "ciemnego oświecenia; ciemnym oświeceniem; Dark Enlightenment; ABC abc ABCu; test testu", concepts,
    )
    assert [(item.concept.id, item.mention_count) for item in found] == [(1, 3), (3, 1), (4, 1)]


def test_exact_sentence_idempotency_and_rebuild(session):
    text = "Tutaj ze względu na cenzurę nie da się go rozbudować bardziej i będziemy używali też koalangu."
    row, = detection.apply_concept_mentions(session, 1, text)
    assert (row.entity_text, row.source, row.mention_count, row.variants) == ("Koalang", "ner", 1, ["koalangu"])
    link = session.scalar(select(ConceptMentionLink))
    assert (link.status, link.name_key) == ("confirmed", "koalang")
    assert detection.apply_concept_mentions(session, 1, text) == []
    session.delete(row)
    session.flush()
    row, = detection.apply_concept_mentions(session, 1, text)
    assert row.entity_text == "Koalang"
    assert len(session.scalars(select(ConceptMentionLink)).all()) == 1
    session.rollback()
    assert not session.scalars(select(DocumentEntity)).all()


@pytest.mark.parametrize("decision", ["deleted", "rejected", "excluded_global", "excluded_author",
                                      "excluded_document", "product_to_entity", "renamed"])
@pytest.mark.parametrize("name", ["Koalang", "koalangu", "Język koali"])
def test_reader_veto_and_later_addition(session, decision, name):
    session.add(EntityReviewDecision(document_id=1, entity_type="conceptName", entity_text=name, decision=decision))
    session.flush()
    assert not detection.apply_concept_mentions(session, 1, "koalangu")
    session.add(EntityReviewDecision(document_id=1, entity_type="conceptName", entity_text=name, decision="entity_added"))
    session.flush()
    assert len(detection.apply_concept_mentions(session, 1, "koalangu")) == 1


@pytest.mark.parametrize("scope,author,document_id,blocked", [
    ("global", None, None, True), ("author", "Author", None, True), ("author", "Other", None, False),
    ("document", None, 1, True), ("document", None, 2, False),
])
def test_exclusions(session, scope, author, document_id, blocked):
    session.add(NerExclusion(entity_type="*", entity_text="koalangu", scope=scope, author=author,
                             document_id=document_id))
    assert bool(detection.apply_concept_mentions(session, 1, "koalangu")) != blocked


def test_rejected_link(session):
    session.add(ConceptMentionLink(document_id=1, concept_id=1, name_key="koalang", surface="Koalang", status="rejected"))
    assert not detection.apply_concept_mentions(session, 1, "koalangu")
    assert session.scalar(select(ConceptMentionLink)).status == "rejected"


@pytest.mark.parametrize("name,variants,linked", [
    ("Koalang", [], False), ("Język koali", [], False), ("Inna nazwa", ["koalangu"], False),
    ("Czytelnik", [], True),
])
def test_manual_row_wins(session, name, variants, linked):
    row = DocumentEntity(document_id=1, entity_type="conceptName", entity_text=name, variants=variants,
                         source="manual", mention_count=9)
    session.add(row)
    if linked:
        session.add(ConceptMentionLink(document_id=1, concept_id=1, name_key="czytelnik", surface=name,
                                      status="confirmed"))
    assert not detection.apply_concept_mentions(session, 1, "koalangu")
    assert row.mention_count == 9


def test_counts_surfaces_and_canonical_case(session):
    row, = detection.apply_concept_mentions(session, 1, "KOALANG koalangu koalangu język koali")
    assert row.mention_count == 4
    assert row.variants == ["koalangu", "język koali"]


@pytest.mark.parametrize("decision", ["deleted", "renamed"])
def test_reader_removal_after_detection_preserves_link_but_never_restores_old_name(session, decision):
    row, = detection.apply_concept_mentions(session, 1, "koalangu")
    session.add(EntityReviewDecision(document_id=1, entity_type="conceptName", entity_text=row.entity_text,
                                      decision=decision, details={"new_text": "Nazwa czytelnika"}))
    if decision == "renamed":
        row.entity_text = "Nazwa czytelnika"
        row.source = "manual"
        row.variants = []
    else:
        session.delete(row)
    session.flush()
    assert not detection.apply_concept_mentions(session, 1, "koalangu")
    assert session.scalar(select(ConceptMentionLink)).status == "confirmed"
    assert not session.scalar(select(DocumentEntity).where(DocumentEntity.entity_text == "Koalang"))


def test_cli_dry_run_apply_and_skip(session, monkeypatch, capsys):
    from imports import backfill_concept_mentions as cli

    monkeypatch.setattr(cli, "Document", StubDocument)
    monkeypatch.setattr(cli, "get_session", lambda: session)
    with patch.object(session, "close"):
        cli.main(["--document-id", "1"])
        assert "would add" in capsys.readouterr().out
        assert not session.scalars(select(DocumentEntity)).all()
        cli.main(["--document-id", "1", "--apply"])
        assert len(session.scalars(select(DocumentEntity)).all()) == 1
        cli.main(["--document-id", "1"])
        assert "existing concept row" in capsys.readouterr().out


@pytest.mark.parametrize("empty_ner", [False, True])
def test_refresh_uses_original_text_after_replays_and_rebuilds(session, empty_ner):
    from contextlib import ExitStack

    from library.entity_service import refresh_document_entities
    from tests.unit.test_entity_service import _session_with_exclusions

    refresh_session = _session_with_exclusions([])
    refresh_session.begin_nested.side_effect = session.begin_nested
    replayed = []

    def replay(*args):
        replayed.append(True)

    # Keep the existing broad NER pipeline mocked; concept persistence uses real SQLite
    # transactions and a real unique (document, type, text) constraint.
    original_apply = detection.apply_concept_mentions
    with ExitStack() as stack:
        stack.enter_context(patch("library.entity_service.extract_entities", return_value=[] if empty_ner else [
            {"text": "Watergate", "lemma": "Watergate", "label": "placeName"},
        ]))
        stack.enter_context(patch("library.entity_service.is_available", return_value=True))
        stack.enter_context(patch("library.entity_service._record_ner_availability"))
        stack.enter_context(patch("library.entity_service._apply_channel_glossary", return_value=("repaired", None)))
        stack.enter_context(patch("library.entity_overrides.replay_manual_added_entities", side_effect=replay))

        def detect(_session, document_id, text):
            assert replayed and text == "koalangu"
            return original_apply(session, document_id, text)

        stack.enter_context(patch.object(detection, "apply_concept_mentions", side_effect=detect))
        for _ in range(2):
            # The refresh deletes derived rows before manual replays.
            for row in session.scalars(select(DocumentEntity)).all():
                session.delete(row)
            session.flush()
            rows = refresh_document_entities(refresh_session, 1, "koalangu")
            assert [row.entity_text for row in rows if row.entity_type == "conceptName"] == ["Koalang"]
        assert len(session.scalars(select(ConceptMentionLink)).all()) == 1


@pytest.mark.parametrize("empty_ner", [False, True])
def test_refresh_detection_failure_rolls_back_savepoint(session, empty_ner, caplog):
    from library.entity_service import refresh_document_entities
    from tests.unit.test_entity_service import _session_with_exclusions

    refresh_session = _session_with_exclusions([])
    refresh_session.begin_nested.side_effect = session.begin_nested

    def failing(*args):
        session.add(DocumentEntity(document_id=1, entity_type="conceptName", entity_text="Partial", variants=[]))
        session.flush()
        raise ValueError("failed midway")

    with (
        patch.object(detection, "apply_concept_mentions", side_effect=failing),
        patch("library.entity_service.extract_entities", return_value=[] if empty_ner else [
            {"text": "Watergate", "lemma": "Watergate", "label": "placeName"},
        ]),
        patch("library.entity_service.is_available", return_value=True),
        patch("library.entity_service._record_ner_availability"),
    ):
        rows = refresh_document_entities(refresh_session, 1, "koalangu")
    assert not [row for row in rows if row.entity_type == "conceptName"]
    assert not session.scalars(select(DocumentEntity)).all()
    assert "Concept detection failed" in caplog.text
    assert detection.apply_concept_mentions(session, 1, "koalangu")  # Outer transaction remains usable.


@pytest.mark.parametrize("surface", ["interregnum", "Interregna", "interregnów", "interregnami", "interregnach"])
def test_latin_neuter_plural(surface):
    assert detection.find_concept_mentions(surface, [concept("Interregnum")])[0].surfaces == [surface]


def test_latin_plural_rule_leaves_polish_um_words_alone():
    assert not detection.find_concept_mentions("roza", [concept("Rozum")])
