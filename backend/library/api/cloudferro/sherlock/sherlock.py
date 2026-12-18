from openai import OpenAI
from library.config_loader import load_config
from library.models.ai_response import AiResponse
from library.default_models import BIELIK_MODEL


# The SDK default can wait roughly 15 minutes after a lost upstream connection.
# Enrichment jobs are persistent and isolate a failed stage, so they should get
# control back promptly rather than blocking the entire analysis queue.
REQUEST_TIMEOUT_S = 90.0

# The SDK default is 2 retries (~0.4 s and ~0.9 s apart), too little for a provider that resets
# connections for a few seconds (seen 2026-12-18: "Connection reset by peer" during TLS start).
# The SDK backs off exponentially (0.5 s .. 8 s) between attempts, so 5 retries cover roughly 15 s.
MAX_RETRIES = 5


def sherlock_get_completion(prompt: str, model: str = BIELIK_MODEL,
                            max_tokens=1000, temperature: float = 0.1,
                            system_prompt: str | None = None,
                            response_format: dict | None = None,
                            image_base64: str | None = None,
                            image_media_type: str = "image/jpeg",
                            frequency_penalty: float | None = None) -> AiResponse:
    """One chat completion against CloudFerro Sherlock.

    system_prompt is sent as a separate system-role message, never
    concatenated with the user prompt. response_format is passed through to
    the API; Sherlock enforces {"type": "json_schema", ...} (verified live
    2026-07-18 — the schema's keys are imposed on the output) but rejects
    {"type": "json_object"} with HTTP 400, so callers wanting structured
    output must provide a full JSON Schema.
    """

    ai_response = AiResponse(query=prompt, model=model)
    cfg = load_config()

    client = OpenAI(
        api_key=cfg.require('CLOUDFERRO_SHERLOCK_KEY'),
        base_url="https://api-sherlock.cloudferro.com/openai/v1",
        timeout=REQUEST_TIMEOUT_S,
        max_retries=MAX_RETRIES,
    )

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    content = prompt
    if image_base64 is not None:
        if image_media_type not in ("image/jpeg", "image/png"):
            raise ValueError("Vision requests support JPEG and PNG")
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{image_media_type};base64,{image_base64}"}},
        ]
    messages.append({"role": "user", "content": content})

    extra_args = {}
    if response_format is not None:
        extra_args["response_format"] = response_format
    if frequency_penalty is not None:
        extra_args["frequency_penalty"] = frequency_penalty

    chat_response = client.chat.completions.create(
        model=model,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
        **extra_args,
    )

    ai_response.id = chat_response.id
    ai_response.response = chat_response.choices[0].message.content
    ai_response.response_text = chat_response.choices[0].message.content
    ai_response.prompt_tokens = chat_response.usage.prompt_tokens
    ai_response.total_tokens = chat_response.usage.total_tokens
    ai_response.completion_tokens = chat_response.usage.completion_tokens

    return ai_response
