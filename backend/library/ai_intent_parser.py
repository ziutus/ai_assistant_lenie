"""LLM-based intent parser for natural language command recognition.

Sends a single user-role message containing the classifier instructions and
the command text. Returns a structured intent with command, args and confidence.
"""

import json
import logging
from library import prompt_templates
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)

CONFIDENCE_THRESHOLD = 0.5

def parse_intent(text: str, model: str | None = None) -> dict:
    """Parse user text into a structured command intent using LLM.

    Args:
        text: Natural language user message.
        model: LLM model to use. If None, reads from config INTENT_PARSER_MODEL.

    Returns:
        Dict with keys: command (str), args (dict), confidence (float).
        On failure returns {"command": "unknown", "args": {}, "confidence": 0.0}.
    """
    if not text or not text.strip():
        return {"command": "unknown", "args": {}, "confidence": 0.0}

    if model is None:
        from library.config_loader import load_config
        cfg = load_config()
        model = cfg.get("INTENT_PARSER_MODEL", DEFAULT_LLM_MODEL)

    # Keep the existing single-message request shape for the intent model.
    sanitized_text = text.strip()[:2000]  # Limit input length to prevent abuse

    try:
        from library.ai import ai_ask
        prompt = prompt_templates.resolve_document_analysis_prompt("intent_parsing", text=sanitized_text)
        ai_response = ai_ask(prompt.user, store_payload=False, model=model, temperature=0.1, max_token_count=256,
                             operation="intent_parsing", prompt_version=prompt.label)
        raw_response = ai_response.response_text
        if not raw_response:
            logger.warning("Empty LLM response for intent parsing")
            return {"command": "unknown", "args": {}, "confidence": 0.0}

        result = _parse_llm_response(raw_response)
        logger.debug("Intent parsed: command=%s, confidence=%.2f", result["command"], result["confidence"])
        return result

    except Exception:
        logger.exception("LLM intent parsing failed")
        return {"command": "unknown", "args": {}, "confidence": 0.0}


def _parse_llm_response(raw: str) -> dict:
    """Parse and validate LLM JSON response.

    Handles markdown code blocks, extra whitespace, and malformed JSON.
    Validates command is in the allowed set and confidence is a valid float.
    """
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        logger.warning("Malformed LLM JSON response: %s", cleaned[:200])
        return {"command": "unknown", "args": {}, "confidence": 0.0}

    if not isinstance(data, dict):
        return {"command": "unknown", "args": {}, "confidence": 0.0}

    allowed_commands = {"version", "count", "check", "add", "info", "search", "unknown"}
    command = data.get("command", "unknown")
    if command not in allowed_commands:
        command = "unknown"

    args = data.get("args", {})
    if not isinstance(args, dict):
        args = {}

    try:
        confidence = float(data.get("confidence", 0.0))
        confidence = max(0.0, min(1.0, confidence))
    except (ValueError, TypeError):
        confidence = 0.0

    if confidence < CONFIDENCE_THRESHOLD:
        command = "unknown"

    return {"command": command, "args": args, "confidence": confidence}
