import importlib.util
import pathlib
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("openai")

from library.api.mistral import mistral_completion as mc  # noqa: E402


def _response(content, finish_reason="stop"):
    response = MagicMock()
    response.id = "r1"
    response.choices = [MagicMock(finish_reason=finish_reason)]
    response.choices[0].message.content = content
    response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.total_tokens = 3, 4, 7
    return response


def _call(model, content="ok", config=None, **kwargs):
    client = MagicMock()
    client.chat.completions.create.return_value = _response(content)
    with patch.object(mc, "OpenAI", return_value=client), \
            patch("library.config_loader.load_config", return_value={"MISTRAL_API_KEY": "fake", **(config or {})}):
        answer = mc.mistral_get_completion("pytanie", model, **kwargs)
    return answer, client.chat.completions.create.call_args.kwargs


def test_mistral_5_sends_low_reasoning_effort_by_default():
    answer, sent = _call("mistral-5-nano", system_prompt="system")
    assert sent["extra_body"] == {"reasoning_effort": "low"}
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert (answer.response_text, answer.total_tokens) == ("ok", 7)


def test_reasoning_effort_is_configurable_and_not_sent_to_older_models():
    assert _call("mistral-5-flash", config={"MISTRAL_REASONING_EFFORT": "High"})[1]["extra_body"] == {
        "reasoning_effort": "high"}
    older = _call("mistral-small-latest", temperature=0.2)[1]
    assert "extra_body" not in older and older["temperature"] == 0.2
    assert "temperature" not in _call("mistral-5-nano", temperature=0.2)[1]


def test_chunked_answer_keeps_only_text():
    content = [{"type": "thinking", "thinking": [{"type": "text", "text": "hmm"}]}, {"type": "text", "text": "tak"}]
    assert _call("mistral-5-flash", content=content)[0].response_text == "tak"


def test_missing_key_is_an_error():
    with patch("library.config_loader.load_config", return_value={}), pytest.raises(RuntimeError, match="MISTRAL"):
        mc.mistral_get_completion("pytanie", "mistral-5-nano")


def test_migration_sql_respects_unique_pricing_version():
    """Run the migration's own SQL: each llm_pricing row needs its own pricing_version."""
    alembic_op = pytest.importorskip("alembic.op")
    path = next(pathlib.Path(__file__).resolve().parents[2].glob("alembic/versions/c5a9e1f3b7d2_*.py"))
    spec = importlib.util.spec_from_file_location("mistral_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE llm_models (model_id TEXT UNIQUE, label TEXT, provider TEXT, external, verified, status TEXT,
                                 context_length, max_output_tokens, added_on TEXT);
        CREATE TABLE llm_pricing (pricing_version TEXT UNIQUE, provider TEXT, model TEXT, pricing_mode TEXT,
                                  input_price_per_million, output_price_per_million, currency TEXT,
                                  effective_from TEXT, effective_to TEXT, notes TEXT);
        CREATE TABLE llm_usage_logs (pricing_version TEXT);
    """)
    with patch.object(alembic_op, "execute", lambda sql: db.execute(sql.replace("DATE '", "'"))):
        migration.upgrade()
        assert db.execute("SELECT count(*) FROM llm_pricing").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM llm_models").fetchone() == (2,)
        migration.downgrade()
    assert db.execute("SELECT count(*) FROM llm_pricing").fetchone() == (0,)
