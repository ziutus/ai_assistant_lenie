"""Names of the default language models, in one place.

``LLM_DEFAULT_MODEL`` (Vault) sets the model of every text task that has no key of its own (``TAGGING_MODEL``,
``NER_CONTEXT_MODEL`` and others still win). It is read once, at start: restart the backend and the workers after
a change. The new model also needs its ``llm_models`` row (provider, so ``ai_ask`` can route it) and its
``llm_pricing`` row. Without the key the built-in name below is used.
"""

from library.config_loader import load_config

# CloudFerro Sherlock. Used as is by the CloudFerro/ARK Labs adapters, which cannot call another provider's model.
BIELIK_MODEL = "Bielik-11B-v3.2-Instruct"
# Still routed so that stored choices and old analysis runs work until CloudFerro switches it off (2026-12-31).
BIELIK_PREVIOUS_MODEL = "Bielik-11B-v3.0-Instruct"


def configured_default_model() -> str:
    try:
        configured = load_config().get("LLM_DEFAULT_MODEL")
    except (SystemExit, Exception):  # no configuration (unit tests, tooling): importing a module must not fail
        configured = None
    return (configured or "").strip() or BIELIK_MODEL


DEFAULT_LLM_MODEL = configured_default_model()
