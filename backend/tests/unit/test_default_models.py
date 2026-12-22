from library import default_models


def test_vault_key_sets_the_default(monkeypatch):
    monkeypatch.setattr(default_models, "load_config", lambda: {"LLM_DEFAULT_MODEL": " Bielik-11B-v9 "})
    assert default_models.configured_default_model() == "Bielik-11B-v9"


def test_built_in_model_without_the_key_or_without_configuration(monkeypatch):
    monkeypatch.setattr(default_models, "load_config", lambda: {})
    assert default_models.configured_default_model() == default_models.BIELIK_MODEL

    def missing():
        raise SystemExit(1)

    monkeypatch.setattr(default_models, "load_config", missing)
    assert default_models.configured_default_model() == default_models.BIELIK_MODEL
