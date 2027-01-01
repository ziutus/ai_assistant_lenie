"""Best-effort Bielik extraction for the editable address form."""
import json
import logging

from library import prompt_templates
from library.address_formatting import ADDRESS_FIELD_LIMITS
from library.ai import ai_ask
from library.config_loader import load_config
from library.default_models import DEFAULT_LLM_MODEL

logger = logging.getLogger(__name__)
DEFAULT_ADDRESS_PARSE_MODEL = DEFAULT_LLM_MODEL
ADDRESS_NOTES_MAX_LENGTH = 1000
ADDRESS_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "parsed_address",
        "schema": {
            "type": "object",
            "properties": {field: {"type": ["string", "null"]} for field in (*ADDRESS_FIELD_LIMITS, "notes")},
            "required": [*ADDRESS_FIELD_LIMITS, "notes"],
            "additionalProperties": False,
        },
    },
}


def parse_address_text(text, *, include_prompt_version=False) -> dict:
    empty = dict.fromkeys((*ADDRESS_FIELD_LIMITS, "notes"))
    try:
        if not isinstance(text, str) or not text.strip():
            return empty
        model = load_config().get("ADDRESS_PARSE_MODEL") or DEFAULT_ADDRESS_PARSE_MODEL
        prompt = prompt_templates.resolve_document_analysis_prompt("address_parse", text=text)
        response = ai_ask(
            prompt.user, model=model, temperature=0.0, max_token_count=1000,
            system_prompt=prompt.system, prompt_version=prompt.label, response_format=ADDRESS_RESPONSE_SCHEMA,
            operation="address_parse", store_payload=False,
        )
        fields = json.loads(response.response_text)
        if not isinstance(fields, dict) or fields.keys() != empty.keys():
            return empty
        if any(value is not None and (not isinstance(value, str) or len(value.strip()) >
                                     (ADDRESS_NOTES_MAX_LENGTH if key == "notes" else ADDRESS_FIELD_LIMITS[key]))
               for key, value in fields.items()):
            return empty
        result = {key: value.strip() or None if value is not None else None for key, value in fields.items()}
        if include_prompt_version:
            result["prompt_version"] = prompt.label
        return result
    except (Exception, SystemExit) as exc:
        # Config.require() may raise SystemExit; configuration/provider/JSON
        # failures must all leave manual entry available. Don't log private text.
        logger.warning("Address parse unavailable (%s)", type(exc).__name__)
        return empty
