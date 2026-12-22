"""Unit tests for library/organization_registry.py — global orgName registry.

docs/adr/adr-038-organization-registry-global-aliases.md reference case: document 9267, "Interia"
(count 2, variants Interii/Interią) + "Interii" (count 2) must merge into one
organization with mention_count 4.
"""

from unittest.mock import MagicMock, patch
from types import SimpleNamespace

import pytest

pytest.importorskip("sqlalchemy")

from library.organization_registry import (  # noqa: E402
    AliasConflictError,
    add_alias,
    ambiguous_alias_candidates,
    ambiguous_alias_candidates_for_forms,
    merge,
    merge_ner_groups,
    normalize_alias,
    rename,
    resolve_alias,
    select_ambiguous_alias_candidate_with_llm,
)


def _execute_result(first=None, all_=None, scalar=None):
    result = MagicMock()
    result.scalars.return_value.first.return_value = first
    result.scalars.return_value.all.return_value = all_ or ([] if first is None else [first])
    result.scalar.return_value = scalar
    return result


class TestMergeNerGroups:
    def test_reference_case_interia_interii(self):
        groups = {
            "Interia": {"count": 2, "variants": ["Interii", "Interią"]},
            "Interii": {"count": 2, "variants": ["Interii"]},
        }
        merged = merge_ner_groups(groups)
        assert len(merged) == 1
        (name, group), = merged.items()
        assert name == "Interia"
        assert group["count"] == 4
        assert set(group["variants"]) == {"Interii", "Interią"}

    def test_no_overlap_keeps_groups_separate(self):
        groups = {
            "Interia": {"count": 2, "variants": ["Interii"]},
            "NATO": {"count": 1, "variants": []},
        }
        merged = merge_ner_groups(groups)
        assert merged.keys() == {"Interia", "NATO"}
        assert merged["Interia"]["count"] == 2
        assert merged["NATO"]["count"] == 1

    def test_transitive_three_way_merge(self):
        # C overlaps with B only, B overlaps with A only — must still merge all three.
        groups = {
            "Alfa": {"count": 1, "variants": ["Alfa Beta"]},
            "Alfa Beta": {"count": 1, "variants": ["Alfa Beta Gamma"]},
            "Gamma": {"count": 1, "variants": ["Alfa Beta Gamma"]},
        }
        merged = merge_ner_groups(groups)
        assert len(merged) == 1
        (_name, group), = merged.items()
        assert group["count"] == 3

    def test_canonical_name_excluded_from_its_own_variants(self):
        groups = {"Interia": {"count": 2, "variants": ["Interii", "Interią"]}}
        merged = merge_ner_groups(groups)
        (name, group), = merged.items()
        assert name == "Interia"
        assert "Interia" not in group["variants"]


class TestNormalizeAlias:
    def test_casefolds_without_stripping_diacritics(self):
        assert normalize_alias("Interią") == "interią"
        assert normalize_alias("  Interia  ") == "interia"


class TestAmbiguousAliasCandidates:
    def test_queries_only_approved_candidates_without_resolving_them(self):
        sudan = MagicMock()
        credit = MagicMock()
        session = MagicMock()
        session.execute.return_value = _execute_result(all_=[sudan, credit])

        assert ambiguous_alias_candidates(session, " SAF ") == [sudan, credit]
        assert session.execute.call_count == 1

    def test_empty_alias_never_queries_database(self):
        session = MagicMock()

        assert ambiguous_alias_candidates(session, "  ") == []
        session.execute.assert_not_called()


class TestAmbiguousAliasCandidatesForForms:
    """A NER group is named after an inflected lemma ("Kongresie"); the curated alias is "Kongres"."""

    @staticmethod
    def _row(alias, organization_id):
        return SimpleNamespace(normalized_alias=normalize_alias(alias), alias=alias, organization_id=organization_id)

    def test_finds_the_alias_under_a_surface_variant_not_the_group_name(self):
        us, india = self._row("Kongres", 1), self._row("Kongres", 2)
        session = MagicMock()
        session.execute.return_value = _execute_result(all_=[us, india])

        form, candidates = ambiguous_alias_candidates_for_forms(session, ["Kongresie", "kongres", "Kongresu"])

        assert form == "kongres"
        assert candidates == [us, india]
        assert session.execute.call_count == 1

    def test_first_listed_form_wins_when_several_are_ambiguous(self):
        senate_a, senate_b = self._row("Senat", 1), self._row("Senat", 2)
        congress = self._row("Kongres", 3)
        session = MagicMock()
        session.execute.return_value = _execute_result(all_=[congress, senate_a, senate_b])

        form, candidates = ambiguous_alias_candidates_for_forms(session, ["Senatem", "Senat", "Kongres"])

        assert (form, candidates) == ("Senat", [senate_a, senate_b])

    def test_no_curated_form_returns_nothing(self):
        session = MagicMock()
        session.execute.return_value = _execute_result(all_=[])

        assert ambiguous_alias_candidates_for_forms(session, ["Interia"]) == ("", [])

    def test_blank_forms_never_query_the_database(self):
        session = MagicMock()

        assert ambiguous_alias_candidates_for_forms(session, ["", "  "]) == ("", [])
        session.execute.assert_not_called()


class TestAmbiguousAliasLlmSelection:
    def test_extra_context_reaches_the_prompt(self, monkeypatch):
        us = SimpleNamespace(id=11, organization=SimpleNamespace(canonical_name="Senat USA"), context_hint="USA")
        pl = SimpleNamespace(id=12, organization=SimpleNamespace(canonical_name="Senat RP"), context_hint="Polska")
        prompts = []

        def fake_ask(prompt, **_kwargs):
            prompts.append(prompt)
            return SimpleNamespace(response_text="11")

        monkeypatch.setattr("library.ai.ai_ask", fake_ask)
        monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "Bielik-11B-v3.0-Instruct")

        chosen = select_ambiguous_alias_candidate_with_llm(
            "Demokraci przejęli Senat po wyborach.", "Tytuł", "Senat", [us, pl],
            extra_context="data publikacji: 2026-11-04; tagi krajów: kraj-stany-zjednoczone",
        )

        assert chosen is us.organization
        assert "KONTEKST DOKUMENTU: data publikacji: 2026-11-04; tagi krajów: kraj-stany-zjednoczone" in prompts[0]

    def test_without_extra_context_the_prompt_has_no_context_line(self, monkeypatch):
        a = SimpleNamespace(id=1, organization=SimpleNamespace(canonical_name="A"), context_hint="x")
        b = SimpleNamespace(id=2, organization=SimpleNamespace(canonical_name="B"), context_hint="y")
        prompts = []
        monkeypatch.setattr(
            "library.ai.ai_ask", lambda prompt, **_kw: prompts.append(prompt) or SimpleNamespace(response_text="NONE"),
        )
        monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "Bielik-11B-v3.0-Instruct")

        assert select_ambiguous_alias_candidate_with_llm("A w tekście", "T", "A", [a, b]) is None
        assert "KONTEKST DOKUMENTU" not in prompts[0]


    def test_selects_only_an_id_from_the_candidate_list(self, monkeypatch):
        sudan = SimpleNamespace(id=11, organization=SimpleNamespace(canonical_name="Siły Zbrojne Sudanu"),
                                context_hint="Sudan")
        credit = SimpleNamespace(id=12, organization=SimpleNamespace(canonical_name="SAF"),
                                 context_hint="Kredyty")
        response = SimpleNamespace(response_text="11")
        monkeypatch.setattr("library.ai.ai_ask", lambda *args, **kwargs: response)
        monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "Bielik-11B-v3.0-Instruct")

        chosen = select_ambiguous_alias_candidate_with_llm(
            "Siłami Zbrojnymi Sudanu (SAF) walczą z RSF.", "Sudan", "SAF", [sudan, credit],
        )

        assert chosen is sudan.organization

    def test_rejects_an_id_outside_the_closed_candidate_list(self, monkeypatch):
        candidate = SimpleNamespace(id=11, organization=SimpleNamespace(canonical_name="SAF"), context_hint="Kredyty")
        other = SimpleNamespace(id=12, organization=SimpleNamespace(canonical_name="Inny SAF"), context_hint="Inne")
        monkeypatch.setattr("library.ai.ai_ask", lambda *args, **kwargs: SimpleNamespace(response_text="999"))
        monkeypatch.setattr("library.article_tagging._tagging_model", lambda: "Bielik-11B-v3.0-Instruct")

        assert select_ambiguous_alias_candidate_with_llm("SAF w tekście", "Tytuł", "SAF", [candidate, other]) is None


class TestResolveAlias:
    def test_matches_alias_table_first(self):
        fake_org = MagicMock(canonical_name="Interia")
        fake_alias = MagicMock(organization=fake_org)
        session = MagicMock()
        session.execute.return_value = _execute_result(first=fake_alias)

        result = resolve_alias(session, "Interii")

        assert result is fake_org
        assert session.execute.call_count == 1

    def test_falls_back_to_canonical_name(self):
        fake_org = MagicMock(canonical_name="Interia")
        session = MagicMock()
        session.execute.side_effect = [
            _execute_result(first=None),           # alias lookup miss
            _execute_result(all_=[fake_org]),        # canonical_name scan
        ]

        result = resolve_alias(session, "Interia")

        assert result is fake_org

    def test_no_match_returns_none(self):
        session = MagicMock()
        session.execute.side_effect = [
            _execute_result(first=None),
            _execute_result(all_=[]),
        ]
        assert resolve_alias(session, "Unknown Corp") is None


class TestAddAlias:
    def test_idempotent_for_same_organization(self):
        org = MagicMock(id=1)
        existing = MagicMock(organization_id=1)
        session = MagicMock()
        session.execute.return_value = _execute_result(first=existing)

        result = add_alias(session, org, "Interii")

        assert result is existing
        session.add.assert_not_called()

    def test_conflict_with_different_organization_raises(self):
        org = MagicMock(id=1)
        existing = MagicMock(organization_id=2)
        session = MagicMock()
        session.execute.return_value = _execute_result(first=existing)

        with pytest.raises(AliasConflictError) as exc_info:
            add_alias(session, org, "Interii")
        assert exc_info.value.existing_organization_id == 2

    def test_creates_new_alias(self):
        org = MagicMock(id=1)
        session = MagicMock()
        session.execute.return_value = _execute_result(first=None)

        row = add_alias(session, org, "Interii", alias_kind="inflection", created_by="manual")

        session.add.assert_called_once()
        added = session.add.call_args.args[0]
        assert added.alias == "Interii"
        assert added.alias_kind == "inflection"
        assert added.created_by == "manual"
        assert row is added


class TestMerge:
    def test_source_and_target_must_differ(self):
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        with pytest.raises(ValueError):
            merge(session, 1, 1)

    def test_country_cannot_be_merged_into_non_country(self):
        source = MagicMock(identifiers=[], id=1, canonical_name="Iran", organization_type="country", aliases=[])
        target = MagicMock(id=2, canonical_name="Irańczycy", organization_type=None)
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        session.get.side_effect = lambda model, id_: {1: source, 2: target}[id_]
        with pytest.raises(ValueError, match="country"):
            merge(session, 1, 2)
        session.delete.assert_not_called()

    def test_missing_organization_raises_lookup_error(self):
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        session.get.side_effect = [None, MagicMock()]
        with pytest.raises(LookupError):
            merge(session, 1, 2)

    def test_repoints_links_and_deletes_orphaned_source(self):
        source = MagicMock(identifiers=[], id=1, canonical_name="Interii", aliases=[])
        target = MagicMock(id=2, canonical_name="Interia")
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        entity = SimpleNamespace(
            prompt_evidence=[{"kind": "organization_alias", "organization_id": 1, "prompt_version": "test-v1"}],
            scoped_mentions=[{"form": "Interii", "quote": "Interii", "prompt_version": "test-v2"}],
        )
        session.get.side_effect = lambda model, id_: {1: source, 2: target, 7: entity}[id_]

        link = MagicMock(document_id=42, organization_id=1, document_entity_id=7)
        # add_alias(): no existing alias conflict
        # merge(): source_links query, then per-link "already on target" check,
        # then remaining-links count for orphan check (0 -> delete)
        session.execute.side_effect = [
            _execute_result(first=None),        # add_alias: no conflict
            _execute_result(all_=[link]),        # source_links
            _execute_result(first=None),         # no existing target link for this document
            _execute_result(), _execute_result(),  # absorb_organization: target/source country ties
            _execute_result(), _execute_result(),  # target/source event roles
            _execute_result(scalar=0),           # remaining links count (orphan check)
        ]

        result = merge(session, 1, 2, make_global_alias=True)

        assert result["organization_id"] == 2
        assert result["canonical_name"] == "Interia"
        assert link.organization_id == 2  # re-pointed, not dropped as duplicate
        assert entity.prompt_evidence is None
        assert entity.scoped_mentions == [{"form": "Interii", "quote": "Interii"}]
        session.delete.assert_called_with(source)
        assert result["source_organization_deleted"] is True

    def test_source_alias_reassigned_via_relationship_not_raw_fk(self):
        # Regression: OrganizationAlias.organization is back_populates="aliases"
        # with cascade="all, delete-orphan" on Organization.aliases. Setting
        # alias.organization_id directly left the alias tracked as a member of
        # source.aliases in the unit of work, so SQLAlchemy silently deleted it
        # as an "orphan" at flush instead of moving it to target — reproduced
        # live (org 277 -> 186 dropped 277's only correct alias). The fix
        # reassigns through alias.organization = target instead.
        alias = MagicMock(normalized_alias="siły zbrojne sudanu", organization_id=1)
        source = MagicMock(identifiers=[], id=1, canonical_name="Siła Zbrojny Sudan", aliases=[alias])
        target = MagicMock(id=2, canonical_name="Siły Zbrojne Sudanu")
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        session.get.side_effect = lambda model, id_: {1: source, 2: target}[id_]
        session.execute.side_effect = [
            _execute_result(first=None),   # add_alias(target, source.canonical_name): no conflict
            _execute_result(first=None),   # alias loop: not already on target
            _execute_result(all_=[]),      # source_links
            _execute_result(), _execute_result(),  # absorb_organization: target/source country ties
            _execute_result(), _execute_result(),  # target/source event roles
            _execute_result(scalar=0),     # orphan check
        ]

        merge(session, 1, 2, make_global_alias=True)

        assert alias.organization is target
        session.delete.assert_called_with(source)

    def test_duplicate_document_link_is_dropped_not_repointed(self):
        source = MagicMock(identifiers=[], id=1, canonical_name="Interii", aliases=[])
        target = MagicMock(id=2, canonical_name="Interia")
        session = MagicMock()
        session.scalar.return_value = None  # no global entity relations
        session.get.side_effect = lambda model, id_: {1: source, 2: target}[id_]

        source_link = MagicMock(document_id=42, organization_id=1, document_entity_id=None)
        target_link_already_exists = MagicMock(document_id=42, organization_id=2)
        session.execute.side_effect = [
            # make_global_alias=False -> add_alias() is never called, no conflict-check execute
            _execute_result(all_=[source_link]),                 # source_links
            _execute_result(first=target_link_already_exists),   # target already linked for this doc
            _execute_result(), _execute_result(),                # absorb_organization: country ties
            _execute_result(), _execute_result(),  # target/source event roles
            _execute_result(scalar=1),                           # remaining links count -> not orphaned
        ]

        result = merge(session, 1, 2, make_global_alias=False)

        session.delete.assert_any_call(source_link)
        assert result["source_organization_deleted"] is False


class TestCommonWordMediaAliases:
    @pytest.mark.parametrize("form", ["Republika", "republiki", "republice", "republikę", "republiką"])
    def test_observed_bare_forms_are_never_aliases(self, form):
        from library.organization_registry import _observe_variant

        session = MagicMock()
        _observe_variant(session, MagicMock(canonical_name="Telewizja Republika"), form)
        session.execute.assert_not_called()
        session.add.assert_not_called()

    def test_resolve_filters_variants_but_keeps_canonical_resolution(self):
        from library.organization_registry import resolve_or_create

        session = MagicMock()
        session.execute.return_value = _execute_result(first=None)
        organization = MagicMock(canonical_name="Telewizja Republika")
        with patch("library.organization_registry.resolve_alias", return_value=organization) as resolve:
            result, _ = resolve_or_create(session, "Telewizja Republika", ["Telewizja Republika", "republikę"])
        assert result is organization
        assert all(call.args[1] != "republikę" for call in resolve.call_args_list)
        assert all("republikę" not in call.args[0].compile().params.values()
                   for call in session.execute.call_args_list)
        session.add.assert_not_called()
        with patch("library.organization_registry.resolve_alias", return_value=organization) as resolve:
            resolve_or_create(session, "republikę")
        resolve.assert_called_once_with(session, "republikę")

    def test_explicit_manual_alias_is_still_allowed(self):
        session = MagicMock()
        session.execute.return_value = _execute_result(first=None)
        row = add_alias(session, MagicMock(), "republikę")
        assert row.alias == "republikę"
        session.add.assert_called_once_with(row)

    def test_manual_add_mention_keeps_surface_without_global_alias(self):
        from library.db.models import OrganizationAlias
        from library.entity_overrides import add_manual_entity

        session = MagicMock()
        session.execute.return_value = _execute_result(first=None)
        organization = MagicMock(id=7, canonical_name="Telewizja Republika")
        with patch("library.organization_registry.resolve_alias", return_value=organization):
            row, result = add_manual_entity(
                session, 11299, "orgName", "republikę", "Telewizja Republika", entities=[],
            )
        assert result is organization
        assert row.source == "manual"
        assert row.variants == ["republikę"]
        assert not any(isinstance(call.args[0], OrganizationAlias) for call in session.add.call_args_list)


class TestRename:
    def test_same_name_is_a_noop(self):
        org = MagicMock(id=1, canonical_name="Unia Europejska")
        session = MagicMock()

        result = rename(session, org, "Unia Europejska")

        assert result is org
        session.execute.assert_not_called()

    def test_empty_name_raises(self):
        org = MagicMock(id=1, canonical_name="unia europejski")
        session = MagicMock()

        with pytest.raises(ValueError):
            rename(session, org, "   ")

    def test_renames_and_keeps_old_name_as_alias(self):
        org = MagicMock(id=1, canonical_name="unia europejski")
        session = MagicMock()
        session.execute.side_effect = [
            _execute_result(first=None),        # rename(): no alias conflict for the new name
            _execute_result(all_=[org]),         # rename(): canonical_name scan (only itself)
            _execute_result(first=None),        # add_alias(old_name): no existing alias
        ]

        result = rename(session, org, "Unia Europejska")

        assert result is org
        assert org.canonical_name == "Unia Europejska"
        added = session.add.call_args.args[0]
        assert added.alias == "unia europejski"

    def test_conflict_with_another_organizations_alias_raises(self):
        org = MagicMock(id=1, canonical_name="unia europejski")
        conflict = MagicMock(organization_id=2)
        session = MagicMock()
        session.execute.return_value = _execute_result(first=conflict)

        with pytest.raises(AliasConflictError) as exc_info:
            rename(session, org, "Unia Europejska")
        assert exc_info.value.existing_organization_id == 2
        assert org.canonical_name == "unia europejski"

    def test_conflict_with_another_organizations_canonical_name_raises(self):
        org = MagicMock(id=1, canonical_name="unia europejski")
        other = MagicMock(id=2, canonical_name="Unia Europejska")
        session = MagicMock()
        session.execute.side_effect = [
            _execute_result(first=None),               # no alias conflict
            _execute_result(all_=[org, other]),          # canonical_name scan finds other
        ]

        with pytest.raises(AliasConflictError) as exc_info:
            rename(session, org, "Unia Europejska")
        assert exc_info.value.existing_organization_id == 2
