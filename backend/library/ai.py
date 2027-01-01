"""LLM provider abstraction (stage 3 of docs/search-contract.md).

``ai_ask()`` routes a prompt to the provider implied by the model name,
measures latency, and records exactly one llm_usage_logs row per call
(success or exception) through the central recorder. The resulting
``UsageRecord`` (tokens, latency, usage_log_id, cost summary with status)
is attached to the response as ``response.usage`` — cost never lives
anywhere else on the response object.

A ``system_prompt`` is passed as a real system-role message to providers
that support it (CloudFerro Sherlock, ARK Labs) and is NEVER concatenated
with the user text; for other providers passing one raises ValueError.
"""

import logging
import time
from contextlib import contextmanager

from library.default_models import BIELIK_MODEL, BIELIK_PREVIOUS_MODEL
from library.models.ai_response import AiResponse

logger = logging.getLogger(__name__)

OPENAI_MODELS = ("gpt-3.5-turbo", "gpt-3.5-turbo-16k", "gpt-4", "gpt-4o", "gpt-4o-2024-05-13", "gpt-4o-mini")
BEDROCK_MODELS = ("amazon.titan-tg1-large", "amazon.nova-micro", "amazon.nova-pro", "aws")
SHERLOCK_MODELS = (BIELIK_MODEL, BIELIK_PREVIOUS_MODEL)
SHERLOCK_VISION_MODELS = ("google/gemma-4-31B-it", "mistralai/Mistral-Small-4-119B-2603")
GOOGLE_MODELS = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")

# Bielik v3.2 repeats list items until the token limit on long extraction answers (9 of 15 stored relation
# prompts were cut, none with this penalty; measured 2026-12-11). Per (model, operation), CloudFerro only.
_FREQUENCY_PENALTY = {(BIELIK_MODEL, "relation_extraction"): 0.2, (BIELIK_MODEL, "relation_extraction_trial"): 0.2}

# Providers whose API accepts a separate system-role message.
_SYSTEM_PROMPT_PROVIDERS = ("cloudferro", "arklabs", "openrouter", "google-vertexai", "mistral")
# Providers accepting response_format; Sherlock enforces json_schema
# (verified live 2026-07-18) but rejects json_object with HTTP 400.
_RESPONSE_FORMAT_PROVIDERS = ("cloudferro", "openrouter", "google-vertexai", "mistral")


def _registry_provider(model: str) -> str | None:
    """Provider of an allowlisted model id that has no built-in routing rule (ADR-032).

    The tuples above are only the built-in rules; a model added through ``POST /llm_models`` (a new Gemini,
    a new Bielik) is routed by the provider recorded in ``llm_models`` — no code change. Never raises.
    """
    known = OPENAI_MODELS + BEDROCK_MODELS + SHERLOCK_MODELS + SHERLOCK_VISION_MODELS + GOOGLE_MODELS
    if model in known or model.startswith(("arklabs/", "openrouter/", "mistral/")):
        return None
    from library import llm_model_store

    return llm_model_store.provider_of(model)


def _unified_tokens(response) -> tuple[int | None, int | None, int | None]:
    """Map prompt/input and completion/output naming variants onto one view."""
    prompt = getattr(response, "prompt_tokens", None)
    if prompt is None:
        prompt = getattr(response, "input_tokens", None)
    completion = getattr(response, "completion_tokens", None)
    if completion is None:
        completion = getattr(response, "output_tokens", None)
    total = getattr(response, "total_tokens", None)
    return prompt, completion, total


def _record_usage(**kwargs):
    """Write the usage row via the central recorder; never let it break the call."""
    try:
        from library.llm_usage.recorder import record_llm_usage
    except ImportError:
        logger.warning("library.llm_usage.recorder unavailable; skipping LLM usage record")
        return None
    try:
        return record_llm_usage(**kwargs)
    except (SystemExit, Exception):
        logger.exception("Recording LLM usage failed")
        return None


@contextmanager
def observe_direct_generation(operation: str, provider: str, model: str, prompt_version: str):
    """Measure an SDK call while leaving its transport intact and omitting request/response payloads."""
    start = time.monotonic()
    metadata = {}
    error_code = None
    try:
        yield metadata
    except BaseException as exc:
        error_code = type(exc).__name__
        raise
    finally:
        _record_usage(
            operation=operation, provider=provider, model=model, prompt_version=prompt_version,
            success=error_code is None, error_code=error_code, latency_ms=int((time.monotonic() - start) * 1000),
            **metadata,
        )


def ai_ask(query: str, model: str, temperature: float = 0.7, max_token_count: int = 4096, top_p: float = 0.9,
           *, system_prompt: str | None = None, response_format: dict | None = None,
           operation: str = "ai_ask", search_interpretation_log_id: int | None = None,
           arklabs_stateful: bool = False, document_id: int | None = None,
           analysis_job_id: str | None = None, analysis_run_id: int | None = None,
           image_base64: str | None = None, image_media_type: str = "image/jpeg",
           store_payload: bool = True, prompt_version: str | None = None,
           prompt_dependencies: dict[str, str] | None = None, bedrock_titan_prompt=None) -> AiResponse:

    # Stored analysis runs and old saved choices still name v3.0, which is retired: they continue on its successor.
    if model == BIELIK_PREVIOUS_MODEL:
        model = BIELIK_MODEL

    registry_provider = _registry_provider(model)
    dependencies = dict(prompt_dependencies or {})

    if image_base64 is not None:
        if model not in SHERLOCK_VISION_MODELS:
            raise ValueError("Image descriptions require a supported Sherlock vision model")
        if image_media_type not in ("image/jpeg", "image/png"):
            raise ValueError("Image descriptions support JPEG and PNG")
        provider = "cloudferro"

        def call():
            from library.api.cloudferro.sherlock.sherlock import sherlock_get_completion

            return sherlock_get_completion(
                query, model=model, max_tokens=max_token_count, temperature=temperature,
                system_prompt=system_prompt, response_format=response_format,
                image_base64=image_base64, image_media_type=image_media_type,
            )

    elif model in OPENAI_MODELS or registry_provider == "openai":
        provider = "openai"
        if model in ("gpt-3.5-turbo", "gpt-3.5-turbo-16k"):
            if len(query) < 8000:
                model = "gpt-3.5-turbo"
            elif len(query) < 16000:
                model = "gpt-3.5-turbo-16k"
            else:
                raise Exception("Too long text for gpt-3.5 models")

        def call(resolved_model=model):
            import library.api.openai.openai_my

            response, tokens = library.api.openai.openai_my.OpenAIClient.get_completion_with_usage(query, resolved_model)
            ai_response = AiResponse(query=query, model=resolved_model)
            ai_response.prompt_tokens = tokens.get("prompt_tokens")
            ai_response.completion_tokens = tokens.get("completion_tokens")
            ai_response.total_tokens = tokens.get("total_tokens")
            if isinstance(response, bytes):
                response = response.decode('utf-8')
            ai_response.response_text = response
            return ai_response

    elif model in BEDROCK_MODELS:
        provider = "aws-bedrock"

        def call():
            import library.api.aws.bedrock_ask

            kwargs = {}
            if model in ("amazon.titan-tg1-large", "aws"):
                from library import prompt_templates

                titan_prompt = bedrock_titan_prompt
                if titan_prompt is None:
                    titan_prompt = prompt_templates.resolve_document_analysis_prompt("bedrock_titan_wrapper", query=query)
                dependencies["bedrock_titan_wrapper"] = titan_prompt.label
                kwargs["titan_prompt"] = titan_prompt
            return library.api.aws.bedrock_ask.query_aws_bedrock(
                query, model, temperature=temperature, max_token_count=max_token_count, top_p=top_p, **kwargs,
            )

    elif model in SHERLOCK_MODELS or registry_provider == "cloudferro":
        provider = "cloudferro"
        penalty = ({"frequency_penalty": _FREQUENCY_PENALTY[(model, operation)]}
                   if (model, operation) in _FREQUENCY_PENALTY else {})

        def call():
            from library.api.cloudferro.sherlock.sherlock import sherlock_get_completion

            return sherlock_get_completion(query, model=model, temperature=temperature,
                                           max_tokens=max_token_count, system_prompt=system_prompt,
                                           response_format=response_format, **penalty)

    elif model.startswith("arklabs/"):
        provider = "arklabs"
        actual_model = model.removeprefix("arklabs/")

        def call():
            from library.api.arklabs.arklabs_completion import arklabs_get_completion

            return arklabs_get_completion(query, model=actual_model, temperature=temperature,
                                          max_tokens=max_token_count, system_prompt=system_prompt,
                                          stateful=arklabs_stateful)

    elif model.startswith("openrouter/"):
        provider = "openrouter"
        # Only the first prefix is ours: "openrouter/openai/gpt-4o-mini" -> OpenRouter id "openai/gpt-4o-mini".
        actual_model = model.removeprefix("openrouter/")

        def call():
            from library.api.openrouter.openrouter_completion import openrouter_get_completion

            return openrouter_get_completion(query, model=actual_model, temperature=temperature,
                                             max_tokens=max_token_count, system_prompt=system_prompt,
                                             response_format=response_format)

    elif model.startswith("mistral/"):
        provider = "mistral"

        def call():
            from library.api.mistral.mistral_completion import mistral_get_completion

            return mistral_get_completion(query, model=model.removeprefix("mistral/"), temperature=temperature,
                                          max_tokens=max_token_count, system_prompt=system_prompt,
                                          response_format=response_format)

    elif model in GOOGLE_MODELS or registry_provider == "google-vertexai":
        provider = "google-vertexai"

        def call():
            import library.api.google.google_vertexai as google_vertexai

            return google_vertexai.connect_to_google_llm_with_role(
                query, model, temperature=temperature, max_output_tokens=max_token_count, top_p=top_p,
                system_prompt=system_prompt, response_format=response_format)

    else:
        raise Exception(f"ERROR: Unknown model {model}")

    if system_prompt is not None and provider not in _SYSTEM_PROMPT_PROVIDERS:
        raise ValueError(
            f"system_prompt is not supported for model {model}; "
            "a system prompt must never be concatenated with the user text"
        )
    if response_format is not None and provider not in _RESPONSE_FORMAT_PROVIDERS:
        raise ValueError(f"response_format is not supported for model {model}")

    def audit_payload(response_text=None, error=None):
        try:
            from library.llm_usage.payloads import build_payload, payload_enabled

            if not store_payload or not payload_enabled():
                return None
            extra = {"response_format": response_format, "temperature": temperature,
                     "max_token_count": max_token_count}
            if image_base64 is not None:
                extra["image"] = "omitted"
            return build_payload(system_prompt=system_prompt, request_text=query,
                                 response_text=response_text, error=error, request_extra=extra)
        except (Exception, SystemExit):
            logger.warning("Building LLM audit payload failed")
            return None

    started = time.monotonic()
    try:
        ai_response = call()
    except Exception as exc:
        _record_usage(
            operation=operation,
            prompt_version=prompt_version or dependencies.get("bedrock_titan_wrapper"),
            **({"prompt_dependencies": dependencies} if dependencies else {}),
            provider=provider,
            model=model,
            payload=audit_payload(error=str(exc)),
            success=False,
            error_code=type(exc).__name__,
            latency_ms=int((time.monotonic() - started) * 1000),
            search_interpretation_log_id=search_interpretation_log_id,
            document_id=document_id, analysis_job_id=analysis_job_id, analysis_run_id=analysis_run_id,
        )
        raise

    latency_ms = int((time.monotonic() - started) * 1000)
    prompt_tokens, completion_tokens, total_tokens = _unified_tokens(ai_response)
    reported = {}
    if provider == "openrouter":
        cost = ai_response.__dict__.pop("_openrouter_reported_cost", None)
        if cost is not None:
            reported = {"reported_cost": cost, "reported_cost_currency": "USD"}
    ai_response.usage = _record_usage(
        **reported,
        payload=audit_payload(response_text=ai_response.response_text),
        operation=operation,
        prompt_version=prompt_version or dependencies.get("bedrock_titan_wrapper"),
        **({"prompt_dependencies": dependencies} if dependencies else {}),
        provider=provider,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        request_id=getattr(ai_response, "id", None),
        latency_ms=latency_ms,
        search_interpretation_log_id=search_interpretation_log_id,
        document_id=document_id, analysis_job_id=analysis_job_id, analysis_run_id=analysis_run_id,
    )
    ai_response.prompt_version = prompt_version or dependencies.get("bedrock_titan_wrapper")
    ai_response.prompt_dependencies = dependencies or None
    return ai_response
