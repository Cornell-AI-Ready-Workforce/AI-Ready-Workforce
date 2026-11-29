from __future__ import annotations

import pytest

from app.core.config import get_settings
from app.core.token_secrets import get_assessment_token_secret, validate_jwt_signing_keys


REPO_EXAMPLE_ASSESSMENT_SECRET = (
    "0123456789abcdef0123456789abcdef"
    "0123456789abcdef0123456789abcdef"
)
JWT_SIGNING_KEYS_REMEDY = (
    "set AIW_JWT_SIGNING_KEYS to a JSON object of key-id -> random secret "
    "of at least 32 bytes (openssl rand -hex 32)"
)


def test_assessment_token_secret_rejects_repo_example_value() -> None:
    settings = get_settings()
    previous_secret = settings.assessment_token_secret
    settings.assessment_token_secret = REPO_EXAMPLE_ASSESSMENT_SECRET
    try:
        with pytest.raises(RuntimeError) as exc_info:
            get_assessment_token_secret()
    finally:
        settings.assessment_token_secret = previous_secret

    assert "AIW_ASSESSMENT_TOKEN_SECRET" in str(exc_info.value)


def test_assessment_token_secret_accepts_non_default_64_hex_value() -> None:
    settings = get_settings()
    previous_secret = settings.assessment_token_secret
    dedicated_secret = "f" * 64
    settings.assessment_token_secret = dedicated_secret
    try:
        assert get_assessment_token_secret() == dedicated_secret
    finally:
        settings.assessment_token_secret = previous_secret


@pytest.mark.parametrize(
    ("signing_keys", "active_kid", "error_code"),
    [
        ({"v1": "aiw-dev-signing-key-change-me-now"}, "v1", "jwt_signing_key_insecure_default"),
        ({"v1": "too-short"}, "v1", "jwt_signing_key_too_short"),
        ({"rotated": "c" * 64}, "v1", "jwt_active_signing_key_missing"),
    ],
)
def test_jwt_signing_keys_reject_unsafe_configs(
    signing_keys: dict[str, str],
    active_kid: str,
    error_code: str,
) -> None:
    with pytest.raises(RuntimeError, match=error_code) as exc_info:
        validate_jwt_signing_keys(signing_keys=signing_keys, active_kid=active_kid)
    assert str(exc_info.value).startswith(error_code)
    assert JWT_SIGNING_KEYS_REMEDY in str(exc_info.value)


def test_jwt_signing_keys_accept_non_default_32_byte_minimum() -> None:
    validate_jwt_signing_keys(signing_keys={"v1": "c" * 32}, active_kid="v1")
