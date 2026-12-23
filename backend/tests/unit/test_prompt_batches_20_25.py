import json
from pathlib import Path

import pytest
from itsdangerous import Signer

from library import pr_analysis, prompt_templates as pt, review_prompt_provenance as provenance
from library.db.models import Person, ToolRecommendation


_FIXTURES = json.loads((Path(__file__).parents[1] / "fixtures" / "prompt_batches_20_25.json").read_text(
    encoding="utf-8"
))


@pytest.mark.parametrize("task", _FIXTURES)
def test_builtin_renders_the_previous_request_byte_for_byte(task):
    template = pt.builtin(task, task)
    pt.validate(task, task, template.system, template.user)
    for example in _FIXTURES[task]:
        rendered = pt.render_document_analysis_prompt(task, template, **example["variables"])
        assert rendered.system == example["system"]
        assert rendered.user.encode("utf-8") == example["user"].encode("utf-8")


def test_only_the_unchanged_proposal_for_the_target_retains_its_label(monkeypatch):
    monkeypatch.setattr(provenance, "_signer", lambda *_args, **_kwargs: Signer("test-only-key"))
    fields = {"description": "Opis osoby."}
    versions = {"description": "entity_description_batch-v2"}
    tokens = provenance.sign_fields(None, ["person", 5], fields, versions)
    assert provenance.accepted_versions(None, ["person", 5], fields, tokens) == versions
    assert provenance.accepted_versions(None, ["person", 6], fields, tokens) == {}
    assert provenance.accepted_versions(None, ["person", 5], {"description": "Opis zmieniony."}, tokens) == {}

    person = Person(description=fields["description"])
    provenance.remember(person, versions)
    person.description = fields["description"]
    assert person.review_prompt_versions == versions
    person.description = "Opis zmieniony."
    assert person.review_prompt_versions is None


def test_removing_a_tag_clears_only_its_attribution():
    item = ToolRecommendation(tags=["cli", "python"], description="Opis narzędzia")
    provenance.remember(item, {"tag:cli": "tool_tag_suggestion-v2", "tag:python": "tool_profile_suggestion-v3",
                               "description": "tool_profile_suggestion-v3"})
    item.tags = ["cli", "docker"]
    assert item.review_prompt_versions == {"tag:cli": "tool_tag_suggestion-v2", "description": "tool_profile_suggestion-v3"}


def test_pr_contract_wording_is_editable_with_the_same_json_example():
    template = pt.builtin(pt.TASK_PR_ANALYSIS, pt.PR_VARIANT)
    edited = template.user.replace("Kody technik:", "Techniki do rozpoznania:")
    pt.validate(pt.TASK_PR_ANALYSIS, pt.PR_VARIANT, None, edited)
    rendered = pr_analysis.render_prompt(edited, title="Tytuł", text="Przykład")
    assert "Techniki do rozpoznania:" in rendered
    assert rendered.count("Zwróć wyłącznie JSON:") == 1
    with pytest.raises(pt.TemplateInvalid, match="kontrakt JSON"):
        pt.validate(pt.TASK_PR_ANALYSIS, pt.PR_VARIANT, None, edited.replace('"conflicts":', '"other":'))
