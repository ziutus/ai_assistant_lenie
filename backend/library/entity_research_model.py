"""Household model choice for entity research from pasted material."""

from library import app_settings

TASK = "entity_research"  # model allowlist of library/llm_model_registry.py
SETTING_KEY = "entity_research_model"  # household default in app_settings


def default_model(session) -> str | None:
    """The saved household choice while it is still allowed, else the tagging model, else the first available model."""
    from library.llm_model_registry import is_selectable, selectable_models

    saved = app_settings.get_setting(session, SETTING_KEY)
    if isinstance(saved, str) and is_selectable(saved, TASK):
        return saved
    from library.article_tagging import _tagging_model

    fallback = _tagging_model()
    if is_selectable(fallback, TASK):
        return fallback
    ids = [item["id"] for item in selectable_models(TASK) if item["available"]]
    return ids[0] if ids else None


def has_saved_choice(session) -> bool:
    return isinstance(app_settings.get_setting(session, SETTING_KEY), str)
