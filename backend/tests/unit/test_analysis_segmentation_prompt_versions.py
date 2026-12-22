import json
from pathlib import Path
from unittest.mock import patch

import pytest
from alembic.script import ScriptDirectory

from library import prompt_templates
from library.db.models import Document
from library.transcript_chapter_suggester import applied_prompt_versions, proposal_sha256, text_sha256
from library.transcript_paragraphs import ParagraphizeResult, apply_paragraphization

TEXT = "Pierwsze zdanie. Drugie zdanie. Trzecie zdanie."


@pytest.mark.parametrize("task", prompt_templates.DOCUMENT_ANALYSIS_TASKS)
def test_builtin_is_valid_and_renders_every_sample(task):
    template = prompt_templates.builtin(task, task)
    prompt_templates.validate(task, task, template.system, template.user)


def _between(text, before, after=""):
    value = text.split(before, 1)[1]
    return value.rsplit(after, 1)[0] if after else value


def _golden_cases():
    goldens = json.loads((Path(__file__).parents[1] / "fixtures" / "analysis_segmentation_prompt_goldens.json")
                         .read_text(encoding="utf-8"))
    for name, value in goldens.items():
        for golden in value if isinstance(value, list) else [value]:
            user = golden["user"]
            if name == "article":
                task = prompt_templates.TASK_ARTICLE_CHUNK
                variables = {"position": 2, "total": 4, "text": _between(user, "--- TEKST ---\n", "\n--- KONIEC ---")}
            elif name.startswith("grouping"):
                task = prompt_templates.TASK_TOPIC_GROUPING
                source = "dokumentu" if name.endswith("article") else "transkrypcji podcastu"
                variables = {"count": 2, "source_desc": source, "chunk_list": _between(user, "Fragmenty:\n")}
            elif name.startswith("synthesis"):
                task = prompt_templates.TASK_DOCUMENT_SYNTHESIS
                source = "dokumentu" if name.endswith("article") else "podcastu YouTube"
                variables = {"source_desc": source, "title": "Tytuł dokumentu",
                             "summaries": _between(user, "--- STRESZCZENIA SEKCJI ---\n", "\n--- KONIEC ---")}
            elif name == "paragraphs":
                task = prompt_templates.TASK_PARAGRAPHIZATION
                variables = {"numbered": _between(user, "ZDANIA:\n")}
            elif name == "chapters":
                task = prompt_templates.TASK_TRANSCRIPT_CHAPTERS
                offset = int(_between(user, "Pierwszy start_sentence: ").split(";")[0])
                variables = {"target": 5, "offset": offset, "numbered": _between(user, '"Tytuł"}]}.\n')}
            else:
                task = prompt_templates.TASK_OUTLINE_BOUNDARIES
                variables = {"payload": user}
            yield name, task, variables, golden


@pytest.mark.parametrize("name,task,variables,golden", list(_golden_cases()))
def test_builtin_renders_the_old_prompt_byte_for_byte(name, task, variables, golden):
    rendered = prompt_templates.render_document_analysis_prompt(task, prompt_templates.builtin(task, task), **variables)
    assert (rendered.system, rendered.user) == (golden["system"], golden["user"])


def test_only_unchanged_chapter_proposals_keep_the_label():
    label = "transcript_chapter_suggestion-v2"
    chapter = {"start_sentence": 0, "title": "Wstęp"}
    fingerprint = proposal_sha256(text_sha256(TEXT), label, chapter)
    assert applied_prompt_versions(TEXT, [{**chapter, "proposal_sha256": fingerprint}], label) == {"1": label}
    edited = {"start_sentence": 0, "title": "Inny tytuł", "proposal_sha256": fingerprint}
    assert applied_prompt_versions(TEXT, [edited], label) == {}
    assert applied_prompt_versions(TEXT, [{**chapter, "proposal_sha256": fingerprint}], "other-v1") == {}


def test_paragraphization_records_labels_only_when_the_text_changes():
    doc = Document(url="https://example.com/a")
    doc.text = "A. B."
    apply_paragraphization(doc, ParagraphizeResult("A. B.", 1, 1, 1, prompt_versions={"0": "x"}))
    assert doc.segmentation_prompt_versions is None
    apply_paragraphization(doc, ParagraphizeResult("A.\n\nB.", 1, 2, 1, prompt_versions={"0": "x"}))
    assert doc.segmentation_prompt_versions == {"paragraphs": {"0": "x"}}


def test_text_edit_without_a_label_clears_the_attribution():
    from sqlalchemy.orm.attributes import set_committed_value

    from library.db import models

    edited, produced = Document(url="https://example.com/a"), Document(url="https://example.com/b")
    for doc in (edited, produced):
        set_committed_value(doc, "text", "stary")
        set_committed_value(doc, "segmentation_prompt_versions", {"outline": "x"})
        doc.text = "nowy"
    produced.set_segmentation_prompt_versions({"outline": "x"})
    with patch.object(models, "logger", create=True):
        models._clear_segmentation_prompt_versions(None, None, edited)
        models._clear_segmentation_prompt_versions(None, None, produced)
    assert edited.segmentation_prompt_versions is None
    assert produced.segmentation_prompt_versions == {"outline": "x"}


def test_migration_follows_the_previous_head():
    scripts = ScriptDirectory(str(Path(__file__).parents[2] / "alembic"))
    assert scripts.get_current_head()  # raises when there is more than one head
    assert scripts.get_revision("2d7f9a4c8e15").down_revision == "7b9d1c4f6a82"
