"""Unit tests for DocumentAnalysisService.create_run in article mode.

LLM calls and DB access are mocked — verifies pipeline routing only:
article mode must skip speaker/filler processing, use the markdown splitter,
call analyze_article_chunk and persist mode/status on the run.
"""

import datetime
import json
from unittest.mock import MagicMock

import pytest

import library.chunk_llm_analysis as llm
import library.document_analysis_service as das
from library import prompt_templates
from library.db.models import Document, DocumentChunk
from library.document_analysis_service import ANALYSIS_MODES, DocumentAnalysisService, _apply_tags


ARTICLE_TEXT = (
    "# Rozdział pierwszy\n\n" + "Zdanie merytoryczne. " * 20
    + "\n\n# Rozdział drugi\n\n" + "Kolejne zdanie. " * 20
)


class FakeDoc:
    id = 42
    title = "Testowy artykuł"
    text = ARTICLE_TEXT
    text_md = None
    text_raw = None
    tags = None


def test_country_tags_are_added_when_thematic_tagging_is_empty(monkeypatch):
    doc = FakeDoc()
    monkeypatch.setattr("library.article_tagging.tag_article_with_llm", lambda text, title, *, provenance=None: [])
    monkeypatch.setattr(
        "library.article_tagging.extract_countries_hybrid", lambda text, title, audit=None: ["kraj-sudan", "kraj-katar"],
    )

    _apply_tags(doc, "Sudan i Katar są omawiane w artykule.")

    assert doc.tags == "kraj-sudan,kraj-katar"


@pytest.fixture
def session():
    s = MagicMock()
    s.added = []
    s.add.side_effect = s.added.append
    return s


@pytest.fixture
def article_env(monkeypatch, session):
    """Patch document lookup, LLM primitives and topic grouping/synthesis."""
    monkeypatch.setattr(
        das.Document, "get_by_id", staticmethod(lambda _s, _id: FakeDoc()),
    )

    calls = {"article": 0, "transcript": 0, "speakers": 0, "fillers": 0, "tagging": 0}

    def fake_article(text, model, position=1, total=1, **_kwargs):
        calls["article"] += 1
        return {
            "type": "TEMAT",
            "topic": f"temat {position}",
            "corrected_text": None,
            "summary": f"streszczenie {position}",
            "rewrite_ratio": None,
        }

    def fail_transcript(*_a, **_kw):
        calls["transcript"] += 1
        raise AssertionError("transcript-mode LLM primitive called in article mode")

    def fail_speakers(*_a, **_kw):
        calls["speakers"] += 1
        raise AssertionError("speaker extraction called in article mode")

    def fail_fillers(text):
        calls["fillers"] += 1
        raise AssertionError("remove_speech_fillers called in article mode")

    monkeypatch.setattr(llm, "analyze_article_chunk", fake_article)
    monkeypatch.setattr(llm, "analyze_chunk", fail_transcript)
    monkeypatch.setattr(llm, "extract_speaker_info", fail_speakers)
    monkeypatch.setattr(llm, "remove_speech_fillers", fail_fillers)
    monkeypatch.setattr(das, "_merge_topics", lambda sections, model, mode="transcript": ([], None))
    monkeypatch.setattr(
        das, "_synthesize", lambda sections, title, model, mode="transcript": ("synteza", None),
    )

    def fake_tag_article(text, title, *, provenance=None):
        calls["tagging"] += 1
        return []

    monkeypatch.setattr("library.article_tagging.tag_article_with_llm", fake_tag_article)
    monkeypatch.setattr("library.article_tagging.extract_countries_hybrid", lambda text, title, audit=None: [])
    monkeypatch.setattr("library.search_terms.generate_search_terms", lambda text, title: ([], "search_terms_generation-builtin"))
    # Keep pipeline routing tests independent of local Vault/NER/LLM configuration.
    monkeypatch.setattr("library.entity_service.extract_entities", lambda _text: [])
    monkeypatch.setattr("library.entity_service.is_available", lambda: False)
    monkeypatch.setattr(llm, "extract_author_info", lambda *_args, **kwargs: [])
    monkeypatch.setattr("library.article_quality.compute_quality", lambda *_args, **_kwargs: {"score": 100, "penalties": []})
    monkeypatch.setattr("library.place_verification.verify_document_places",
                        lambda *_args: {"resolved": [], "tagged": []})
    monkeypatch.setattr("library.person_registry.resolve_document_persons",
                        lambda *_args: {"linked": [], "skipped": []})
    return calls


class TestSzumType:
    def test_parse_zrodla_header(self):
        from library.chunk_llm_analysis import parse_rewritten_chunk
        chunk_type, topic, rest = parse_rewritten_chunk("### ZRODLA: publikacje naukowe\n")
        assert chunk_type == "ZRODLA"
        assert topic == "publikacje naukowe"
        assert rest == ""

    def test_parse_szum_header(self):
        from library.chunk_llm_analysis import parse_rewritten_chunk
        t, topic, rest = parse_rewritten_chunk("### SZUM: nawigacja portalu WP\n")
        assert t == "SZUM"
        assert topic == "nawigacja portalu WP"
        assert rest == ""

    def test_article_chunk_szum_has_no_summary(self, monkeypatch):
        monkeypatch.setattr(
            llm, "call_model",
            lambda prompt, model, max_tokens, **kwargs: ("### SZUM: menu i stopka strony\ncokolwiek", 10),
        )
        result = llm.analyze_article_chunk("Wróć na POLSKA ŚWIAT...", "m")
        assert result["type"] == "SZUM"
        assert result["topic"] == "menu i stopka strony"
        assert result["summary"] is None
        assert result["corrected_text"] is None

    def test_article_chunk_temat_strips_streszczenie_prefix(self, monkeypatch):
        monkeypatch.setattr(
            llm, "call_model",
            lambda prompt, model, max_tokens, **kwargs: ("### TEMAT: konflikt USA-Iran\nStreszczenie: Analiza sytuacji.", 10),
        )
        result = llm.analyze_article_chunk("Treść merytoryczna.", "m")
        assert result["type"] == "TEMAT"
        assert result["summary"] == "Analiza sytuacji."


class TestCombinedTranscriptAnalysis:
    @pytest.fixture(autouse=True)
    def builtin_prompts(self, monkeypatch):
        monkeypatch.setattr(prompt_templates, "load_active_prompt", prompt_templates.builtin)

    def test_sherlock_combines_rewrite_and_summary_in_strict_json(self, monkeypatch):
        calls = []
        corrected = "To jest pełny tekst transkrypcji z poprawioną interpunkcją."

        def fake_call(prompt, model, max_tokens, **kwargs):
            calls.append((prompt, model, max_tokens, kwargs))
            return (
                json.dumps({
                    "type": "TEMAT",
                    "topic": "poprawiona interpunkcja",
                    "summary": "Krótka synteza fragmentu.",
                    "corrected_text": corrected,
                }),
                100,
            )

        monkeypatch.setattr(llm, "call_model", fake_call)
        result = llm.analyze_chunk(
            "To jest pełny tekst transkrypcji z poprawiona interpunkcja",
            "Bielik-11B-v3.0-Instruct",
        )

        assert result == {
            "type": "TEMAT",
            "topic": "poprawiona interpunkcja",
            "summary": "Krótka synteza fragmentu.",
            "corrected_text": corrected,
            "rewrite_ratio": 102,
            "prompt_versions": dict.fromkeys(
                ("type", "topic", "summary", "corrected_text", "rewrite_ratio"), "chunk_combined_analysis-builtin",
            ),
        }
        assert len(calls) == 1
        assert calls[0][3]["response_format"] == llm._COMBINED_TRANSCRIPT_RESPONSE_SCHEMA
        assert calls[0][3]["system_prompt"] == prompt_templates.builtin(
            "chunk_combined_analysis", "chunk_combined_analysis",
        ).system
        assert calls[0][3]["operation"] == "chunk_combined_analysis"

    def test_sherlock_retries_and_rejects_prompt_leak(self, monkeypatch):
        calls = []

        def fake_call(*_args, **_kwargs):
            calls.append(1)
            return (json.dumps({
                "type": "TEMAT",
                "topic": "temat",
                "summary": "Podsumowanie.",
                "corrected_text": "Wykonaj DWIE rzeczy. To jest fragment transkrypcji.",
            }), 100)

        monkeypatch.setattr(llm, "call_model", fake_call)
        with pytest.raises(ValueError, match="failed validation"):
            llm.analyze_combined_transcript_chunk(
                "To jest fragment transkrypcji z wystarczającą liczbą słów.",
                "Bielik-11B-v3.0-Instruct",
            )
        assert len(calls) == 2

    def test_arklabs_keeps_two_pass_compatibility(self, monkeypatch):
        monkeypatch.setattr(llm, "rewrite_chunk_text", lambda *_a, **_kw: ("### TEMAT: test\nTekst.", 100, "chunk_rewrite-v1"))
        monkeypatch.setattr(llm, "summarize_chunk_text", lambda *_a, **_kw: ("Streszczenie.", "chunk_summary-v1"))
        result = llm.analyze_chunk("Tekst.", "arklabs/model")
        assert result["corrected_text"] == "Tekst."
        assert result["summary"] == "Streszczenie."

    def test_sherlock_falls_back_to_two_pass_after_failed_combined_validation(self, monkeypatch):
        monkeypatch.setattr(
            llm, "analyze_combined_transcript_chunk",
            lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("failed validation")),
        )
        monkeypatch.setattr(llm, "rewrite_chunk_text", lambda *_a, **_kw: ("### TEMAT: test\nTekst.", 100, "chunk_rewrite-v1"))
        monkeypatch.setattr(llm, "summarize_chunk_text", lambda *_a, **_kw: ("Streszczenie.", "chunk_summary-v1"))
        result = llm.analyze_chunk("Tekst.", "Bielik-11B-v3.0-Instruct")
        assert result["corrected_text"] == "Tekst."
        assert result["summary"] == "Streszczenie."


class TestArticleMode:
    def test_invalid_mode_raises(self, session):
        service = DocumentAnalysisService(session)
        with pytest.raises(ValueError, match="Invalid mode"):
            service.create_run(doc_id=42, model="m", mode="ksiazka")

    def test_modes_constant(self):
        assert ANALYSIS_MODES == ("transcript", "article")

    def test_article_run_persists_mode_and_status(self, session, article_env):
        service = DocumentAnalysisService(session)
        run = service.create_run(doc_id=42, model="test-model", mode="article")

        assert run.mode == "article"
        assert run.status == "created"
        assert run.speakers == []
        # 2 commits: entity_service's own isolated commit of ner_unavailable_at
        # (NER unreachable in this test env — no real ner_service) + the run persist.
        assert session.commit.call_count == 2

    def test_article_chunks_have_no_corrected_text(self, session, article_env):
        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        chunks = [o for o in session.added if isinstance(o, DocumentChunk)]
        assert len(chunks) >= 2
        assert all(c.corrected_text is None for c in chunks)
        assert all(c.rewrite_ratio is None for c in chunks)
        assert all(c.seg_start is None and c.seg_end is None for c in chunks)
        assert [c.position for c in chunks] == list(range(1, len(chunks) + 1))

    def test_article_mode_skips_transcript_pipeline(self, session, article_env):
        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert article_env["article"] >= 2
        assert article_env["transcript"] == 0
        assert article_env["speakers"] == 0
        assert article_env["fillers"] == 0

    def test_split_only_makes_no_llm_calls(self, session, article_env):
        service = DocumentAnalysisService(session)
        run = service.create_run(
            doc_id=42, model="test-model", mode="article", chunk_size=300, split_only=True,
        )

        assert article_env["article"] == 0
        assert article_env["transcript"] == 0
        assert run.synthesis is None
        chunks = [o for o in session.added if isinstance(o, DocumentChunk)]
        assert len(chunks) >= 2
        assert all(c.type == "TEMAT" and c.status == "pending" for c in chunks)
        assert all(c.topic is None and c.summary is None and c.corrected_text is None for c in chunks)
        from library.db.models import DocumentTopicSection
        sections = [o for o in session.added if isinstance(o, DocumentTopicSection)]
        assert sections == []

    def test_tags_document_using_synthesis_text(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))
        captured = {}

        def fake_tag_article(text, title, *, provenance=None):
            captured["text"] = text
            return ["geopolityka"]

        monkeypatch.setattr("library.article_tagging.tag_article_with_llm", fake_tag_article)
        monkeypatch.setattr(
            "library.article_tagging.extract_countries_hybrid", lambda text, title, audit=None: ["kraj-polska"],
        )

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert captured["text"] == "synteza"
        assert doc.tags == "geopolityka,kraj-polska"

    def test_generates_search_terms_once_after_full_analysis(self, session, article_env, monkeypatch):
        doc = Document(id=42, title="Testowy artykuł", text=ARTICLE_TEXT)
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))
        generate = MagicMock(return_value=(["NDA", "audyt umowy"], "search_terms_generation-v5"))
        monkeypatch.setattr("library.search_terms.generate_search_terms", generate)

        DocumentAnalysisService(session).create_run(
            doc_id=42, model="test-model", mode="article", chunk_size=300,
        )

        assert doc.search_terms == "NDA, audyt umowy"
        assert doc.search_terms_prompt_version == "search_terms_generation-v5"
        generate.assert_called_once_with("synteza", doc.title)

    def test_tagging_skipped_for_split_only(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300, split_only=True)

        assert article_env["tagging"] == 0
        assert doc.tags is None

    def test_tagging_merges_with_existing_tags(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        doc.tags = "kraj-niemcy"
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))
        monkeypatch.setattr("library.article_tagging.tag_article_with_llm", lambda text, title, *, provenance=None: ["wojsko"])
        monkeypatch.setattr(
            "library.article_tagging.extract_countries_hybrid", lambda text, title, audit=None: ["kraj-niemcy", "kraj-polska"],
        )

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert doc.tags == "kraj-niemcy,wojsko,kraj-polska"

    def test_single_chunk_run_skips_merge_topics_and_still_tags(self, session, article_env, monkeypatch):
        """Regression: a single-chunk run used to end up with empty topic_sections
        AND empty synthesis, starving 11b's tagging_text and silently leaving
        doc.tags unset (found via a live /lenie-obsidian-note run on a real one-topic
        article — 42 documents affected on the NAS DB at time of fix)."""
        doc = FakeDoc()
        doc.text = "Krótki akapit merytoryczny o jednym temacie. " * 5
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))

        def fake_article(text, model, position=1, total=1, **_kwargs):
            return {
                "type": "TEMAT", "topic": "jedyny temat",
                "corrected_text": None, "summary": "streszczenie jedynego chunka",
                "rewrite_ratio": None,
            }

        def fail_merge_topics(*_a, **_kw):
            raise AssertionError("_merge_topics should be skipped for a single-chunk run")

        monkeypatch.setattr(llm, "analyze_article_chunk", fake_article)
        monkeypatch.setattr(das, "_merge_topics", fail_merge_topics)
        monkeypatch.setattr(das, "_synthesize", lambda sections, title, model, mode="transcript": ("", None))

        captured = {}

        def fake_tag_article(text, title, *, provenance=None):
            captured["text"] = text
            return ["geopolityka"]

        monkeypatch.setattr("library.article_tagging.tag_article_with_llm", fake_tag_article)
        monkeypatch.setattr("library.article_tagging.extract_countries_hybrid", lambda text, title, audit=None: [])

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=5000)

        chunks = [o for o in session.added if isinstance(o, DocumentChunk)]
        assert len(chunks) == 1
        assert captured["text"] == "streszczenie jedynego chunka"
        assert doc.tags == "geopolityka"

    def test_default_mode_is_transcript(self, session, article_env, monkeypatch):
        """Without mode argument the transcript pipeline runs (fillers get called)."""
        # Un-fail the transcript primitives — record calls instead
        monkeypatch.setattr(llm, "remove_speech_fillers", lambda t: t)
        monkeypatch.setattr(
            llm, "analyze_chunk",
            lambda *a, **kw: {
                "type": "TEMAT", "topic": "t", "corrected_text": "x",
                "summary": "s", "rewrite_ratio": 100,
            },
        )
        service = DocumentAnalysisService(session)
        run = service.create_run(doc_id=42, model="test-model")

        assert run.mode == "transcript"
        assert article_env["article"] == 0


class TestPublishedOnBackfill:
    """create_run() step 2b: backfill published_on from a relative-date
    artifact (e.g. interia.pl's "Wczoraj, HH:MM") resolved against
    ingested_at — dok. 8865, zob. resolve_relative_publication_date."""

    INGESTED_AT = datetime.datetime(2026, 4, 13, 7, 10, 45)

    def test_backfills_from_relative_date_artifact(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        doc.text_md = "Wczoraj, 12:58\n\n" + ARTICLE_TEXT
        doc.ingested_at = self.INGESTED_AT
        doc.published_on = None
        doc.published_on_method = None
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert doc.published_on == datetime.date(2026, 4, 12)
        assert doc.published_on_method == "relative"

    def test_does_not_overwrite_existing_published_on(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        doc.text_md = "Wczoraj, 12:58\n\n" + ARTICLE_TEXT
        doc.ingested_at = self.INGESTED_AT
        doc.published_on = datetime.date(2026, 1, 1)
        doc.published_on_method = "manual"
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert doc.published_on == datetime.date(2026, 1, 1)
        assert doc.published_on_method == "manual"

    def test_no_artifact_leaves_published_on_none(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        doc.ingested_at = self.INGESTED_AT
        doc.published_on = None
        doc.published_on_method = None
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))

        service = DocumentAnalysisService(session)
        service.create_run(doc_id=42, model="test-model", mode="article", chunk_size=300)

        assert doc.published_on is None
        assert doc.published_on_method is None


class TestAuthorBiographyIsolationOnLateDetection:
    """create_run() step 11b2: when the byline is only discovered by the LLM
    fallback (i.e. AFTER this run's text was already split — see the
    article-mode branch earlier in create_run(), which only isolates the
    trailing "o autorze" widget when the byline is known ahead of time),
    extract_trailing_author_biography() gets a second chance to strip it
    from doc.text_md so the NEXT run/reclean doesn't re-surface it as its
    own chunk. See [[project_article_author_detection]]/doc 9270 (money.pl/
    o2.pl bio widget)."""

    BIO_TEXT = (
        "Jan Kowalski Dziennikarz o2.pl\n\n"
        "Zajmował się dziennikarstwem od 2010 roku, pracował w kilku redakcjach lokalnych."
    )

    def test_bio_isolated_and_persisted_when_author_discovered_late(
        self, session, article_env, monkeypatch,
    ):
        doc = FakeDoc()
        doc.byline = None
        doc.text_md = ARTICLE_TEXT.rstrip() + "\n\n" + self.BIO_TEXT
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))
        monkeypatch.setattr(llm, "extract_author_info", lambda text, model, *, provenance=None: ["Jan Kowalski"])

        def fake_set_authors(_session, doc, names, method, *, prompt_version=None):
            doc.byline = ", ".join(names)
            return {"linked": [], "skipped": []}

        monkeypatch.setattr("library.author_service.set_document_authors", fake_set_authors)

        bio_calls = []
        monkeypatch.setattr(
            "library.author_biography.process_author_biography",
            lambda _session, _doc, bio, _model: bio_calls.append(bio) or {
                "person_id": 1, "status": "auto_applied",
            },
        )

        DocumentAnalysisService(session).create_run(
            doc_id=42, model="test-model", mode="article", chunk_size=300,
        )

        assert doc.byline == "Jan Kowalski"
        assert bio_calls == [self.BIO_TEXT]
        assert "Zajmował się dziennikarstwem" not in doc.text_md

    def test_no_bio_found_leaves_text_md_untouched(self, session, article_env, monkeypatch):
        doc = FakeDoc()
        doc.byline = None
        doc.text_md = ARTICLE_TEXT
        monkeypatch.setattr(das.Document, "get_by_id", staticmethod(lambda _s, _id: doc))
        monkeypatch.setattr(llm, "extract_author_info", lambda text, model, *, provenance=None: ["Jan Kowalski"])

        monkeypatch.setattr(
            "library.author_service.set_document_authors",
            lambda _session, doc, names, method, *, prompt_version=None: setattr(doc, "byline", ", ".join(names))
            or {"linked": [], "skipped": []},
        )
        bio_calls = []
        monkeypatch.setattr(
            "library.author_biography.process_author_biography",
            lambda *a, **kw: bio_calls.append(a) or {"person_id": 1, "status": "auto_applied"},
        )

        DocumentAnalysisService(session).create_run(
            doc_id=42, model="test-model", mode="article", chunk_size=300,
        )

        assert doc.byline == "Jan Kowalski"
        assert bio_calls == []
        assert doc.text_md == ARTICLE_TEXT


def test_country_confirmation_prompt_shows_mentions_beyond_the_excerpt(monkeypatch):
    import types

    from library import article_tagging

    prompts = []

    def fake_ask(prompt, **_kwargs):
        prompts.append(prompt)
        return types.SimpleNamespace(response_text="Izrael")

    monkeypatch.setattr("library.ai.ai_ask", fake_ask)
    text = "Wstęp. " * 600 + "Rozmowy z Izraelem trwają."

    assert article_tagging.extract_countries_hybrid(text, "Tytuł") == ["kraj-izrael"]
    assert "FRAGMENTY Z DALSZEJ CZĘŚCI TEKSTU" in prompts[0]
    assert "Rozmowy z Izraelem" in prompts[0]


def test_create_run_tagging_usage_context(session, article_env, monkeypatch):
    from library import article_tagging, search_terms
    from library.llm_usage.context import current_usage_context, llm_usage_context
    from types import SimpleNamespace
    import importlib

    # Restore the real LLM leaves hidden by the pipeline-routing fixture.
    importlib.reload(article_tagging)
    importlib.reload(search_terms)
    doc = Document(id=42, title="Testowy artykuł", text=ARTICLE_TEXT)
    monkeypatch.setattr(Document, "get_by_id", staticmethod(lambda _s, _id: doc))
    template_session = MagicMock()
    template_session.__enter__.return_value.scalar.return_value = None
    monkeypatch.setattr(search_terms.prompt_templates, "get_session", lambda: template_session)
    monkeypatch.setattr(article_tagging, "_tagging_model", lambda: "test-model")
    monkeypatch.setattr(article_tagging, "extract_countries_hybrid", lambda *a, **kw: [])
    seen = []

    def ask(*args, **kwargs):
        seen.append((kwargs["operation"], current_usage_context()))
        return SimpleNamespace(response_text="technologia")

    monkeypatch.setattr("library.ai.ai_ask", ask)
    with llm_usage_context(analysis_job_id="job", analysis_run_id=91):
        DocumentAnalysisService(session).create_run(doc_id=42, model="test-model", mode="article")
        assert current_usage_context() == (None, "job", 91)
    assert ("thematic_tagging", (42, "job", 91)) in seen
    assert ("search_terms_generation", (42, "job", 91)) in seen
