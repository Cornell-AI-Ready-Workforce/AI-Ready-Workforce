import pytest
from fastapi import HTTPException

from app.core import secrets, security
from app.core.config import Settings, get_settings
from app.core.secrets import load_managed_secrets


def test_managed_secrets_raises_when_required_but_disabled():
    settings = get_settings()
    prior_enabled = settings.managed_secrets_enabled
    prior_required = settings.managed_secrets_required
    try:
        settings.managed_secrets_enabled = False
        settings.managed_secrets_required = True
        with pytest.raises(RuntimeError, match="managed_secrets_required"):
            load_managed_secrets()
    finally:
        settings.managed_secrets_enabled = prior_enabled
        settings.managed_secrets_required = prior_required


def test_managed_secrets_noop_when_optional_and_disabled():
    settings = get_settings()
    prior_enabled = settings.managed_secrets_enabled
    prior_required = settings.managed_secrets_required
    try:
        settings.managed_secrets_enabled = False
        settings.managed_secrets_required = False
        load_managed_secrets()
    finally:
        settings.managed_secrets_enabled = prior_enabled
        settings.managed_secrets_required = prior_required


def test_managed_secrets_rejects_undersized_resolved_jwt_key(monkeypatch):
    settings = get_settings()
    prior_signing_keys = settings.jwt_signing_keys
    monkeypatch.setattr(settings, "managed_secrets_enabled", True)
    monkeypatch.setattr(settings, "managed_secrets_required", True)
    monkeypatch.setattr(settings, "jwt_signing_keys_secret_id", "secret-id")
    monkeypatch.setattr(settings, "jwt_active_kid", "v1")
    monkeypatch.setattr(secrets, "_fetch_secret_string", lambda _secret_id: '{"v1":"too-short"}')

    with pytest.raises(RuntimeError, match="jwt_signing_key_too_short"):
        load_managed_secrets()

    assert settings.jwt_signing_keys == prior_signing_keys


def _settings_without_signing_keys(monkeypatch) -> Settings:
    monkeypatch.delenv("AIW_JWT_SIGNING_KEYS", raising=False)
    settings = Settings()
    assert settings.managed_secrets_enabled is False
    return settings


def test_unset_signing_keys_default_to_empty(monkeypatch) -> None:
    settings = _settings_without_signing_keys(monkeypatch)
    assert settings.jwt_signing_keys == {}


def test_unset_signing_keys_fail_managed_secret_loading(monkeypatch) -> None:
    settings = _settings_without_signing_keys(monkeypatch)
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)

    with pytest.raises(RuntimeError, match="jwt_active_signing_key_missing"):
        load_managed_secrets()


def test_unset_signing_keys_cannot_mint_access_token(monkeypatch) -> None:
    settings = _settings_without_signing_keys(monkeypatch)
    monkeypatch.setattr(security, "get_settings", lambda: settings)

    with pytest.raises(HTTPException) as exc_info:
        security.issue_access_token(
            role="admin",
            user_id="admin_1",
            tenant_id="tenant_a",
        )
    assert exc_info.value.detail == "Signing key not configured"
