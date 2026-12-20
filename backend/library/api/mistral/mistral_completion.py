"""Mistral chat completions called directly (OpenAI-compatible API), without an intermediary.

Internal model ids are ``mistral/<api id>``. The key is ``MISTRAL_API_KEY``. ``MISTRAL_REASONING_EFFORT``
(``low`` / ``high`` / ``max``, the values Mistral 5 accepts) applies to Mistral 5 models only and defaults to
``low``: reasoning cannot be switched off, and a long run can spend the whole answer budget and return no text.
Mistral 5 also rejects ``temperature`` (the reasoning effort controls it), so it is not sent for those models.
"""

import logging

from openai import OpenAI

from library.models.ai_response import AiResponse

logger = logging.getLogger(__name__)

MISTRAL_BASE_URL = "https://api.mistral.ai/v1"
MISTRAL_PREFIX = "mistral/"
REQUEST_TIMEOUT_SECONDS = 180
DEFAULT_REASONING_EFFORT = "low"
_REASONING_MODEL_PREFIXES = ("mistral-5",)


def _answer_text(content) -> str:
    """The answer without the reasoning trace: a plain string, or the ``text`` chunks of a chunked answer."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for chunk in content:
        data = chunk if isinstance(chunk, dict) else chunk.model_dump()
        if data.get("type") == "text":
            parts.append(data.get("text") or "")
    return "".join(parts)


def mistral_get_completion(prompt: str, model: str, max_tokens: int = 1000, temperature: float = 0.1,
                           system_prompt: str | None = None, response_format: dict | None = None) -> AiResponse:
    """``model`` is the Mistral API id without the internal ``mistral/`` prefix (e.g. ``mistral-5-nano``)."""
    from library.config_loader import load_config

    config = load_config()
    api_key = config.get("MISTRAL_API_KEY")
    if not api_key:
        raise RuntimeError("MISTRAL_API_KEY is not configured")

    client = OpenAI(api_key=api_key, base_url=MISTRAL_BASE_URL, timeout=REQUEST_TIMEOUT_SECONDS, max_retries=1)
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    extra_args = {"response_format": response_format} if response_format is not None else {}
    if model.startswith(_REASONING_MODEL_PREFIXES):
        effort = str(config.get("MISTRAL_REASONING_EFFORT") or DEFAULT_REASONING_EFFORT).strip().lower()
        extra_args["extra_body"] = {"reasoning_effort": effort}
    else:
        extra_args["temperature"] = temperature
    chat_response = client.chat.completions.create(model=model, messages=messages, max_tokens=max_tokens, **extra_args)

    choice = chat_response.choices[0]
    ai_response = AiResponse(query=prompt, model=model)
    ai_response.id = chat_response.id
    ai_response.response_text = _answer_text(choice.message.content)
    if not ai_response.response_text and choice.finish_reason == "length":
        logger.warning("Mistral %s used the whole answer budget (%s tokens) without an answer", model, max_tokens)
    usage = getattr(chat_response, "usage", None)
    if usage is not None:
        ai_response.prompt_tokens = usage.prompt_tokens
        ai_response.completion_tokens = usage.completion_tokens
        ai_response.total_tokens = usage.total_tokens
    return ai_response
