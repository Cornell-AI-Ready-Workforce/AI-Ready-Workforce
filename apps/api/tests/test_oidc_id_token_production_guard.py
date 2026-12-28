"""OIDC ID-token verification must not accept HS256 shared-secret tokens in
production. HS256 with the client_secret as the signing key is a demo/test
convenience; in production it is an algorithm-confusion / shared-key risk — a
real IdP publishes asymmetric keys via jwks_uri. When no jwks_uri is configured,
production must refuse rather than silently fall back to the shared secret.
"""

from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.services.sso.oidc import SSOError, _resolve_id_token_verification_key

_HS_KEY = "demo-shared-secret"


def test_hs256_fallback_allowed_outside_production() -> None:
    get_settings.cache_clear()
    try:
        key, algorithms = _resolve_id_token_verification_key(
            sso_config={}, client_secret=_HS_KEY, id_token=""
        )
    finally:
        get_settings.cache_clear()
    assert key == "demo-shared-secret"
    assert algorithms == ["HS256"]


def test_hs256_fallback_rejected_in_production(monkeypatch) -> None:
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    get_settings.cache_clear()
    try:
        with pytest.raises(SSOError, match="jwks_uri"):
            _resolve_id_token_verification_key(sso_config={}, client_secret=_HS_KEY, id_token="")
    finally:
        get_settings.cache_clear()
