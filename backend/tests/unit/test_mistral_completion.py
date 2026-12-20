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
