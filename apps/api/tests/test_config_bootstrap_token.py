from app.core.config import Settings


def test_settings_accepts_app_bootstrap_token_alias(monkeypatch):
    monkeypatch.delenv("AIW_AUTH_BOOTSTRAP_TOKEN", raising=False)
    monkeypatch.setenv("AIW_BOOTSTRAP_TOKEN", "shared-dev-token")

    assert Settings().auth_bootstrap_token == "shared-dev-token"


def test_settings_prefers_explicit_auth_bootstrap_token(monkeypatch):
    monkeypatch.setenv("AIW_AUTH_BOOTSTRAP_TOKEN", "api-dev-token")
    monkeypatch.setenv("AIW_BOOTSTRAP_TOKEN", "shared-dev-token")

    assert Settings().auth_bootstrap_token == "api-dev-token"
