from __future__ import annotations

import re
from collections.abc import Mapping

from app.core.config import get_settings


_REPO_DEFAULT_SIGNING_KEYS = frozenset(
    {
        "aiw-dev-signing-key-change-me",
        "aiw-dev-signing-key-change-me-now",
    }
)
_REPO_DEFAULT_ASSESSMENT_SECRETS = frozenset(
    {
        "0123456789abcdef0123456789abcdef"
        "0123456789abcdef0123456789abcdef",
    }
)
JWT_SIGNING_KEYS_REMEDY = (
    "set AIW_JWT_SIGNING_KEYS to a JSON object of key-id -> random secret "
    "of at least 32 bytes (openssl rand -hex 32)"
)


def _jwt_signing_key_error(code: str) -> RuntimeError:
    return RuntimeError(f"{code} — {JWT_SIGNING_KEYS_REMEDY}")


def validate_jwt_signing_keys(
    *,
    signing_keys: Mapping[str, str],
    active_kid: str,
) -> None:
    if active_kid not in signing_keys:
        raise _jwt_signing_key_error("jwt_active_signing_key_missing")
    for key_id, signing_key in signing_keys.items():
        if signing_key in _REPO_DEFAULT_SIGNING_KEYS:
            raise _jwt_signing_key_error(
                f"jwt_signing_key_insecure_default:{key_id}"
            )
        if len(signing_key.encode("utf-8")) < 32:
            raise _jwt_signing_key_error(f"jwt_signing_key_too_short:{key_id}")


def get_assessment_token_secret() -> str:
    settings = get_settings()
    dedicated_secret = (settings.assessment_token_secret or "").strip()
    if dedicated_secret:
        if not re.fullmatch(r"[a-fA-F0-9]{64}", dedicated_secret):
            raise RuntimeError("assessment_launch_token_secret_invalid")
        if dedicated_secret in _REPO_DEFAULT_ASSESSMENT_SECRETS:
            raise RuntimeError(
                "assessment_launch_token_secret_insecure_default: set "
                "AIW_ASSESSMENT_TOKEN_SECRET to a non-default 64-hex secret"
            )
        return dedicated_secret
    signing_key = settings.jwt_signing_keys.get(settings.jwt_active_kid)
    if signing_key is None:
        raise RuntimeError("assessment_launch_token_secret_missing")
    validate_jwt_signing_keys(
        signing_keys=settings.jwt_signing_keys,
        active_kid=settings.jwt_active_kid,
    )
    return signing_key
