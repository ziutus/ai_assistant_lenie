"""Real library cases, with every provider mocked."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library import org_ambiguous_words as words
from library.db.models import DocumentEntity, NerExclusion
from library.entity_service import filter_entities_to_text, get_document_entities
from library.models.stalker_document_type import StalkerDocumentType
from library.prompt_templates import builtin

PARTY = "Rząd PiSu dużo mówił, a niewiele zrobił i rząd Platformy kontynuuje tego rodzaju linie."
SUPPORT = "To jest główna narracja użytkowników wspierających Platformę."
DOMAINS = "Bez tych domen Platformy w wyniku operacji stały się nieczynne."
LAUNCHER = "poinformowała o zniszczeniu Platformy Wyrzutni rakiet balistycznych w Alhudajdzie."
OTHER = "ukraińskiego Parlamentu ze zdelegalizowanej partii politycznej Opozycyjna Platforma - Za Życie"
CONFIG = {"OPENROUTER_ENABLED": True, "OPENROUTER_API_KEY": "test", "NER_CONTEXT_MODEL": "test"}


def row(name=words.TARGET):
    return DocumentEntity(id=1, document_id=7774, entity_type="orgName", entity_text=name,
                          variants=[], mention_count=0, source="ner")


@pytest.fixture
def providers():
    with patch.object(words, "load_config", return_value=CONFIG), patch.object(
        words.fabryka_client, "choose_openrouter", return_value=("po", {"confidence": 0.92}),
    ) as decision, patch("library.ai.ai_ask", return_value=SimpleNamespace(
        response_text=json.dumps({"odpowiedz": "partia_platforma_obywatelska"}),
    )) as ask:
        yield decision, ask


def session():
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalar.return_value = None
    return result


def refresh(db, rows, text=PARTY, exclusions=(), kind="youtube"):
    return words.refresh_mentions(db, 7774, rows, text,
                                  SimpleNamespace(title="Tytuł", document_type=kind, byline="Autor"), exclusions)


def test_real_candidates_and_bound():
    assert [m["form"] for m in words.find_mentions([row("Opozycyjna Platforma - Za Życie")],
            "\n## Rozdział\n" + " ".join([PARTY, SUPPORT, DOMAINS, LAUNCHER, OTHER]))] == [
                "Platformy", "Platformę", "Platformy"]
    assert words.find_mentions([], "platforma platformy PLATFORMA Platformami Platforma Obywatelska") == []
    assert len(words.find_mentions([], "Platforma działa. " * 100)) == 48
    mentions = words.find_mentions([], "## A\nPlatforma działa. Platformę poparto.\n## B\nInne.")
    assert mentions[1]["context"] == "Platforma działa. [[Platformę]] poparto."


@pytest.mark.parametrize("answer,raw,accepted", [
    ("po", {"confidence": 0.6}, True), ("po", {"confidence": 0.59}, False),
    ("po", {"confidence": 0.34}, False), ("po", {"probabilities": {"po": 0.92}}, True),
    ("po", {}, False), ("po", {"confidence": True}, False),
    ("inna", {"confidence": 1}, False), ("nie", {"confidence": 1}, False),
])
def test_threshold(providers, answer, raw, accepted):
    decision, ask = providers
    decision.return_value = answer, raw
    target = row()
    refresh(session(), [target])
    assert bool(target.scoped_mentions) == accepted
    label = decision.call_args.kwargs["prompt_version"]
    assert label == "ner_org_ambiguous_word_decision-builtin"
    assert all(mention["prompt_version"] == label for mention in target.scoped_mentions or [])
    assert decision.call_args.kwargs["model"] == "typesafe/jev-1.13"
    ask.assert_not_called()


@pytest.mark.parametrize("kind", ["obsidian_note", "email", "text_message", "text", "social_media_post", None,
                                 "future_private_type", *[kind for kind in StalkerDocumentType
                                                          if kind.name not in words.PUBLIC_DOCUMENT_TYPES]])
def test_private_never_calls_models_or_creates_row(providers, kind):
    decision, ask = providers
    db, rows = session(), []
    with patch.object(words, "load_config") as config:
        assert refresh(db, rows, kind=kind) is True
        config.assert_not_called()
    assert rows == []
    db.add.assert_not_called()
    decision.assert_not_called()
    ask.assert_not_called()


@pytest.mark.parametrize("disabled", [True, False])
@pytest.mark.parametrize("kind", ["youtube", "webpage", "link", "movie", StalkerDocumentType.youtube])
def test_fallback(providers, disabled, kind):
    decision, ask = providers
    decision.side_effect = RuntimeError("down")
    with patch.object(words, "load_config", return_value={**CONFIG, "OPENROUTER_ENABLED": not disabled}):
        target = row()
        refresh(session(), [target], kind=kind)
    assert target.scoped_mentions
    ask.assert_called_once()
    assert decision.call_count == (0 if disabled else 1)
    assert ask.call_args.kwargs["operation"] == "ner_org_ambiguous_word_verification"
    assert ask.call_args.kwargs["system_prompt"] == builtin(words.TASK, words.TASK).system
    assert target.scoped_mentions[0]["prompt_version"] == ask.call_args.kwargs["prompt_version"]
    assert ask.call_args.kwargs["response_format"]["json_schema"]["strict"] is True


def test_create_without_bare_alias_and_reuse(providers):
    db, rows = session(), []
    with patch("library.organization_registry.resolve_or_create", return_value=(
        SimpleNamespace(id=42, canonical_name=words.TARGET), "canonical_matched",
    )) as resolve:
        refresh(db, rows)
        resolve.assert_called_once_with(db, words.TARGET, [])
        assert len(rows) == 1
        assert rows[0].mention_count == 0 and rows[0].variants == [] and rows[0].source == "ner"
        refresh(db, rows)
        assert resolve.call_count == 1
    assert len(rows[0].scoped_mentions) == 1
    link = db.add.call_args_list[1].args[0]
    assert link.organization_id == 42


def test_reuse_linked_row(providers):
    db, target = session(), row("PO")
    db.scalars.return_value.all.side_effect = [[], [target.id]]
    refresh(db, [target])
    assert target.scoped_mentions
    db.add.assert_not_called()


def test_no_candidate_or_no_acceptance_never_creates(providers):
    decision, ask = providers
    db = session()
    refresh(db, [], LAUNCHER)
    decision.assert_not_called()
    ask.assert_not_called()
    decision.return_value = "nie", {"confidence": 1}
    refresh(db, [], DOMAINS)
    db.add.assert_not_called()


@pytest.mark.parametrize("name", ["platforma", "PLATFORMY", words.TARGET])
@pytest.mark.parametrize("scope", ["global", "document", "author"])
def test_exclusions(providers, name, scope):
    refresh(session(), [], exclusions=[NerExclusion(entity_type="orgName", entity_text=name, scope=scope,
                                                  document_id=7774, author="Autor")])
    providers[0].assert_not_called()
    providers[1].assert_not_called()


@pytest.mark.parametrize("verdict", ["deleted", "rejected"])
def test_reviewer_deletion(providers, verdict):
    db = session()
    db.scalars.return_value.all.return_value = [SimpleNamespace(entity_text=words.TARGET, decision=verdict)]
    refresh(db, [])
    providers[0].assert_not_called()


def test_composition_and_atomic_failure(providers):
    from library.org_bare_heads import refresh_scoped_mentions

    target = row()
    refresh(session(), [target])
    before = target.scoped_mentions
    refresh_scoped_mentions([target], PARTY)
    assert target.scoped_mentions == before
    coalition = {"form": "koalicja", "quote": "inna koalicja"}
    target.scoped_mentions = [*before, coalition]
    refresh(session(), [target], SUPPORT)
    assert coalition in target.scoped_mentions
    before = target.scoped_mentions
    providers[0].side_effect = [("po", {"confidence": 1}), RuntimeError("down")]
    providers[1].side_effect = RuntimeError("also down")
    refresh(session(), [target], PARTY + SUPPORT)
    assert target.scoped_mentions is before
    refresh(session(), [], PARTY + SUPPORT)


def test_drop_only_bare_groups_and_refresh_never_resolves_them(providers):
    from library.entity_service import refresh_document_entities
    from test_entity_service import _session_with_exclusions

    groups = {("orgName", name): {"variants": []} for name in ["platforma", "PLATFORMY", "Platforma JD.com"]}
    words.drop_bare_groups(groups)
    assert list(groups) == [("orgName", "Platforma JD.com")]
    with patch("library.entity_service.extract_entities", return_value=[
        {"text": "Platformy", "lemma": "platforma", "label": "orgName"},
    ]), patch("library.entity_service.resolve_or_create") as resolve:
        refresh_document_entities(_session_with_exclusions([]), 7774, LAUNCHER)
    resolve.assert_not_called()


def test_zero_base_count_document_chapter_and_description(providers):
    from library.entity_description_batch import candidates_for_chapter

    target = row()
    refresh(session(), [target])
    db = session()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [target]
    grouped = get_document_entities(db, 7774)
    assert grouped["orgName"][0]["count"] == 1
    grouped["orgName"][0]["organization_id"] = 42
    chapter = filter_entities_to_text(grouped, PARTY)
    assert chapter["orgName"][0]["count"] == 1
    assert candidates_for_chapter(chapter)[0].mentions == 1
    assert filter_entities_to_text(grouped, DOMAINS)["orgName"] == []


@pytest.mark.parametrize("rebuild", [False, True])
def test_refresh_failure_preserves_previous_even_when_rebuilt(providers, rebuild):
    from library.entity_service import refresh_document_entities
    from test_entity_service import _session_with_exclusions

    db = _session_with_exclusions([])
    db.get.return_value.document_type = "youtube"
    db.query.return_value.filter.return_value.all.return_value = []
    previous = row()
    previous.scoped_mentions = [{"form": "Platformy", "quote": "poprzedni rząd Platformy"}]
    execute_original = db.execute.side_effect

    def execute(statement, *args, **kwargs):
        result = execute_original(statement, *args, **kwargs)
        if "FROM document_entities" in str(statement):
            if "document_entities.source !=" in str(statement):
                result.scalars.return_value.all.return_value = [previous]
            else:
                inserted = [r for call in db.add_all.call_args_list for r in call.args[0]
                            if isinstance(r, DocumentEntity)]
                result.scalars.return_value.all.return_value = inserted if rebuild else [previous]
        return result

    db.execute.side_effect = execute
    providers[0].side_effect = RuntimeError("decision down")
    providers[1].side_effect = RuntimeError("fallback down")
    name = words.TARGET if rebuild else "platforma"
    with patch("library.entity_service.extract_entities", return_value=[
        {"text": name, "lemma": name, "label": "orgName"},
    ]), patch("library.entity_service.resolve_or_create", return_value=(None, None)):
        rows = refresh_document_entities(db, 7774, PARTY)
    target = next(r for r in rows if r.entity_text == words.TARGET)
    assert target.scoped_mentions == previous.scoped_mentions
    assert (target is not previous) == rebuild
    assert (previous in [call.args[0] for call in db.delete.call_args_list]) == rebuild


@pytest.mark.parametrize("outcome", ["rejected", "no_candidates", "failure", "excluded", "deleted", "private"])
@pytest.mark.parametrize("protection", [None, "approved", "manual", "other_evidence"])
def test_refresh_cleans_empty_retained_target_with_audit(providers, outcome, protection):
    from library.db.models import DocumentOrganization, DocumentRelationshipRemoval
    from library.entity_service import refresh_document_entities
    from test_entity_service import _session_with_exclusions

    exclusion = NerExclusion(entity_type="orgName", entity_text="platforma", scope="document", document_id=7774)
    db = _session_with_exclusions([exclusion] if outcome == "excluded" else [])
    db.get.return_value.document_type = "email" if outcome == "private" else "youtube"
    db.get.return_value.title = "Tytuł"
    target = row()
    if protection == "manual":
        target.source = "manual"
    previous = [{"form": "Platformy", "quote": "poprzedni rząd Platformy"}]
    target.scoped_mentions = list(previous)
    other = {"form": "koalicja", "quote": "potwierdzona koalicja"}
    link = DocumentOrganization(id=10, document_id=7774, document_entity_id=target.id,
                                organization_id=42, confidence="canonical_matched",
                                review_status="approved" if protection == "approved" else None)
    db.query.return_value.filter.return_value.all.return_value = [target] if protection == "manual" else []
    execute_original = db.execute.side_effect

    def execute(statement, *args, **kwargs):
        result = execute_original(statement, *args, **kwargs)
        sql = str(statement)
        if "FROM document_entities" in sql:
            result.scalars.return_value.all.return_value = (
                [] if "document_entities.source !=" in sql and protection == "manual" else [target])
        elif "FROM document_organizations" in sql:
            result.scalars.return_value.all.return_value = [link]
        return result

    def scalars(statement, *args, **kwargs):
        result = MagicMock()
        sql = str(statement)
        values = []
        if "JOIN organizations" in sql:
            values = [target.id]
        elif "FROM entity_review_decisions" in sql and outcome == "deleted":
            # Only the sense step is exercised here; replay is mocked below.
            values = [SimpleNamespace(entity_text=words.TARGET, decision="deleted")]
        elif "FROM document_organizations" in sql:
            values = [link]
        result.all.return_value = values
        return result

    db.execute.side_effect = execute
    db.scalars.side_effect = scalars
    decision, ask = providers
    decision.return_value = "nie", {"confidence": 1}
    if outcome == "failure":
        decision.side_effect = RuntimeError("decision unavailable")
        ask.side_effect = RuntimeError("fallback unavailable")

    def bare_heads(*args, **kwargs):
        if protection == "other_evidence":
            target.scoped_mentions = [*target.scoped_mentions, other]

    from contextlib import ExitStack

    with ExitStack() as stack:
        for replay in ("replay_manual_place_decisions", "replay_manual_organization_decisions",
                       "replay_manual_added_entities", "replay_product_merges", "replay_entity_relevance_decisions"):
            stack.enter_context(patch("library.entity_overrides." + replay))
        stack.enter_context(patch("library.org_bare_heads.refresh_scoped_mentions", side_effect=bare_heads))
        stack.enter_context(patch("library.entity_service.extract_entities", return_value=[
            {"text": "Platformy", "lemma": "platforma", "label": "orgName"},
        ]))
        rows = refresh_document_entities(db, 7774, LAUNCHER if outcome == "no_candidates" else PARTY)

    removed = [call.args[0] for call in db.delete.call_args_list]
    should_remove = protection is None and outcome != "failure"
    assert (target in removed) == should_remove
    assert (link in removed) == should_remove
    assert (target in rows) == (not should_remove and protection != "manual")
    audits = [call.args[0] for call in db.add.call_args_list
              if isinstance(call.args[0], DocumentRelationshipRemoval)]
    assert len(audits) == (2 if should_remove else 0)
    if should_remove:
        assert {a.relation_type for a in audits} == {"entity", "organization"}
        assert all(a.removal_reason == "ner_refresh" and a.document_id == 7774 for a in audits)
        assert next(a for a in audits if a.relation_type == "entity").snapshot == {
            "entity_type": "orgName", "entity_text": words.TARGET, "variants": [], "source": "ner"}
        assert next(a for a in audits if a.relation_type == "organization").snapshot == {
            "organization_id": 42, "document_entity_id": target.id,
            "confidence": "canonical_matched", "review_status": None}
    if outcome == "failure":
        assert all(mention in target.scoped_mentions for mention in previous)
    elif protection == "other_evidence":
        assert target.scoped_mentions == [other]
    else:
        assert target.scoped_mentions is None
    if outcome in ("no_candidates", "excluded", "deleted", "private"):
        decision.assert_not_called()
        ask.assert_not_called()
