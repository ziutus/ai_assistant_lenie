"""Automatic per-channel analysis after captions: stage selection, chapters, idempotency, safety."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library import channel_auto_analysis as caa
from library.feed_source_service import validate_feed_values

TRANSCRIPT = "Wstęp.\n\n## Jeden\n\nTekst jeden.\n\n## Reklama\n\nKup teraz.\n\n## Trzy\n\nTekst trzy."


def doc(**values):
    return SimpleNamespace(**dict(dict(id=7, text=TRANSCRIPT, text_md=None, chapter_types=None, title="T"), **values))


def test_only_temat_chapters_with_text_are_analysed_in_editor_numbering():
    assert caa.analyzable_chapters(doc(chapter_types=["TEMAT", "REKLAMA", "TEMAT"])) == [0, 1, 3]
    assert caa.analyzable_chapters(doc()) == [0, 1, 2, 3]
    assert caa.analyzable_chapters(doc(text="Bez nagłówków, sam tekst.")) == [0]
    assert caa.analyzable_chapters(doc(text="## Jeden\n\nTekst.")) == [1]  # empty preamble is not chapter 0


def test_channel_stages_union_in_pipeline_order():
    feeds = [SimpleNamespace(auto_analysis=["tones", "ner"]), SimpleNamespace(auto_analysis=["periods"])]
    with patch("library.document_countries.channel_feeds", return_value=feeds):
        assert caa.channel_auto_stages(MagicMock(), doc()) == ["ner", "periods", "tones"]
    with patch("library.document_countries.channel_feeds", return_value=[SimpleNamespace(auto_analysis=[])]):
        assert caa.channel_auto_stages(MagicMock(), doc()) == []


def test_enqueue_is_skipped_without_opt_in_and_idempotent_per_text():
    with (
        patch("library.document_countries.channel_feeds", return_value=[SimpleNamespace(auto_analysis=[])]),
        patch.object(caa, "enqueue") as enqueue,
    ):
        assert caa.enqueue_channel_auto_analysis(MagicMock(), doc()) is None
    enqueue.assert_not_called()
    with patch.object(caa, "enqueue") as enqueue, patch.object(caa, "_text_digest", return_value="abc"):
        caa.enqueue_channel_auto_analysis(MagicMock(), doc(), ["ner", "tones"])
    args, kwargs = enqueue.call_args
    assert args[1] == "channel_auto_analysis"
    assert args[2] == {"document_id": 7, "stages": ["ner", "tones"], "text_digest": "abc"}
    assert kwargs["idempotency_key"] == "channel_auto_analysis:7:abc"


def run_job(stages, existing=None, model="local-model", document=None):
    session = MagicMock()
    session.get.return_value = document or doc()
    job = SimpleNamespace(id="j1", parameters={"document_id": 7, "stages": stages})
    calls = []

    def recorder(name):
        def refresh(sess, d, mdl, **kwargs):
            calls.append((name, mdl, kwargs))

        return refresh

    with (
        patch("library.chapter_analysis_model.default_model", return_value=model),
        patch.object(caa, "heartbeat"),
        patch.object(caa, "_chapters_with_rows", side_effect=lambda s, stage, i: set((existing or {}).get(stage, ()))),
        patch("library.time_periods.refresh_document_periods", recorder("periods")),
        patch("library.tones.refresh_document_tones", recorder("tones")),
        patch("library.timeline_events.refresh_document_events", recorder("events")),
    ):
        result = caa.execute_channel_auto_analysis(session, job)
    return result, calls


def test_chapter_stages_use_default_model_editor_numbering_and_no_knowledge_mode():
    result, calls = run_job(["periods", "events", "tones"])
    assert [(n, kw["chapter_position"]) for n, _, kw in calls] == [
        (stage, pos) for stage in ("periods", "events", "tones") for pos in (0, 1, 2, 3)
    ]
    assert {m for _, m, _ in calls} == {"local-model"}
    assert all(kw["editor_numbering"] for _, _, kw in calls)
    assert all(kw["knowledge"] is False for n, _, kw in calls if n == "events")
    assert result["chapters"]["tones"] == {"analysed": 4, "skipped_existing": 0, "failed": 0}


def test_existing_chapter_results_are_never_overwritten():
    result, calls = run_job(["tones"], existing={"tones": {1, 2}})
    assert [kw["chapter_position"] for _, _, kw in calls] == [0, 3]
    assert result["chapters"]["tones"]["skipped_existing"] == 2


def test_one_failing_chapter_does_not_stop_the_rest():
    session = MagicMock()
    session.get.return_value = doc()
    job = SimpleNamespace(id="j1", parameters={"document_id": 7, "stages": ["tones"]})
    seen = []

    def flaky(sess, d, mdl, **kwargs):
        seen.append(kwargs["chapter_position"])
        if kwargs["chapter_position"] == 1:
            raise RuntimeError("boom")

    with (
        patch("library.chapter_analysis_model.default_model", return_value="m"),
        patch.object(caa, "heartbeat"),
        patch.object(caa, "_chapters_with_rows", return_value=set()),
        patch("library.tones.refresh_document_tones", flaky),
    ):
        result = caa.execute_channel_auto_analysis(session, job)
    assert seen == [0, 1, 2, 3]
    assert result["chapters"]["tones"]["failed"] == 1 and result["chapters"]["tones"]["analysed"] == 3
    assert "boom" in result["warnings"][0]
    session.rollback.assert_called()


def test_no_model_means_no_chapter_calls():
    result, calls = run_job(["tones"], model=None)
    assert calls == [] and "chapter_stages" in result["skipped"]


def test_ner_skips_a_document_that_already_has_entities():
    session = MagicMock()
    session.scalar.return_value = True
    result = {"skipped": {}}
    caa._run_ner(session, doc(), result)
    assert result["skipped"]["ner"] == "document already has entities"


def test_ner_outage_retries_the_job_after_the_other_stages():
    from library.ner_client import NERServiceUnavailable

    session = MagicMock()
    session.get.return_value = doc()
    job = SimpleNamespace(id="j1", parameters={"document_id": 7, "stages": ["ner", "tones"]})
    with (
        patch.object(caa, "_run_ner", side_effect=NERServiceUnavailable("down")),
        patch.object(caa, "heartbeat"),
        patch("library.chapter_analysis_model.default_model", return_value="m"),
        patch.object(caa, "_chapters_with_rows", return_value=set()),
        patch("library.tones.refresh_document_tones") as tones,
    ):
        with pytest.raises(RuntimeError):
            caa.execute_channel_auto_analysis(session, job)
    assert tones.call_count == 4


def test_feed_validation_accepts_known_stages_in_pipeline_order_and_rejects_others():
    base = {"type": "youtube_channel", "channel_id": "UC1", "auto_analysis": ["tones", "ner"]}
    assert validate_feed_values(base)["auto_analysis"] == ["ner", "tones"]
    with pytest.raises(ValueError):
        validate_feed_values({**base, "auto_analysis": ["ner", "magic"]})
    with pytest.raises(ValueError):
        validate_feed_values({**base, "auto_analysis": "ner"})


def test_backfill_requires_stages_and_caps_limit():
    feed = SimpleNamespace(auto_analysis=[])
    with pytest.raises(ValueError):
        caa.backfill_feed(MagicMock(), feed)
    feed = SimpleNamespace(auto_analysis=["ner"])
    with (
        patch.object(caa, "feed_documents_to_backfill", return_value=[doc()]) as pick,
        patch.object(caa, "enqueue_channel_auto_analysis", return_value=SimpleNamespace(id="j")) as queue,
    ):
        out = caa.backfill_feed(MagicMock(), feed, limit=999)
        dry = caa.backfill_feed(MagicMock(), feed, limit=2, dry_run=True)
    assert pick.call_args_list[0].args[2] == caa.BACKFILL_MAX
    assert out["queued"] == [{"document_id": 7, "job_id": "j"}] and dry["queued"] == []
    assert queue.call_count == 1
