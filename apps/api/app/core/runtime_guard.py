"""Production runtime-environment safety guard.

Validates that the process environment is safely hardened before the API boots
under ``AIW_RUNTIME_ENV=production`` (Postgres least-privilege roles, managed
secrets, no dev-default credentials, dev portal off, S3 object storage, etc.).

This lives in ``app.core`` — not ``scripts`` — because it is application boot
logic: ``app.main`` calls :func:`enforce_production_runtime_env` at import time so
safety is independent of the launcher. The ``scripts/validate_runtime_env.py``
CLI is a thin wrapper over :func:`collect_runtime_env_failures` for pre-boot
checks in launch scripts and CI.
"""

from __future__ import annotations

import json
import os
import re
from urllib.parse import unquote, urlsplit

from app.core.runtime_mode import RuntimeModeConfigError, is_production, parse_runtime_env, parse_synthetic_staging
from app.core.token_secrets import (
    JWT_SIGNING_KEYS_REMEDY,
    validate_jwt_signing_keys,
)
from app.providers.model_catalog import SUPPORTED_MODEL_IDS
from app.core.analytics_delivery_config import AnalyticsDeliveryConfig, AnalyticsDeliveryConfigError


def _missing(name: str) -> bool:
    value = os.getenv(name)
    return value is None or not value.strip()


def _truthy(name: str) -> bool:
    value = os.getenv(name, "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _falsey(name: str) -> bool:
    value = os.getenv(name, "").strip().lower()
    return value in {"0", "false", "no", "off"}


def _postgres_url(name: str) -> bool:
    value = os.getenv(name, "").strip().lower()
    return value.startswith(("postgresql://", "postgresql+", "postgres://"))


def _url_user(name: str) -> str:
    return unquote(urlsplit(os.getenv(name, "").strip()).username or "")


def _s3_bucket_name_valid(value: str) -> bool:
    if not 3 <= len(value) <= 63:
        return False
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", value):
        return False
    if ".." in value:
        return False
    if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", value):
        return False
    reserved_prefixes = ("xn--",)
    reserved_suffixes = ("-s3alias", "--ol-s3", ".mrap", "--x-s3", "--table-s3")
    return not value.startswith(reserved_prefixes) and not value.endswith(reserved_suffixes)


def smoke_provider_refused() -> bool:
    """Production mode allows the smoke provider only with AIW_SYNTHETIC_STAGING on a dedicated tier.

    Boot validation applies it to AIW_MODEL_PROVIDER; provider build applies it to the
    tenant-resolved provider, so both read the same variables the same way.
    """
    runtime_env = parse_runtime_env(os.getenv("AIW_RUNTIME_ENV"))
    synthetic_staging = parse_synthetic_staging(os.getenv("AIW_SYNTHETIC_STAGING"))
    dedicated_tier = os.getenv("AIW_DEPLOY_TIER", "").strip().lower() == "dedicated"
    return is_production(runtime_env) and not (synthetic_staging and dedicated_tier)


def _bootstrap_token_configured() -> bool:
    return not _missing("AIW_AUTH_BOOTSTRAP_TOKEN") or not _missing("AIW_BOOTSTRAP_TOKEN")


def _jwt_signing_keys_configured() -> bool:
    return not _missing("AIW_JWT_SIGNING_KEYS") or not _missing("AIW_JWT_SIGNING_KEYS_SECRET_ID")


def _hex_secret_64(name: str) -> bool:
    return re.fullmatch(r"[a-fA-F0-9]{64}", os.getenv(name, "").strip()) is not None


def _aws_secrets_manager_secret_arn(name: str) -> bool:
    return (
        re.fullmatch(
            r"arn:aws(?:-[a-z0-9]+)?:secretsmanager:[a-z0-9-]+:\d{12}:secret:\S+",
            os.getenv(name, "").strip(),
        )
        is not None
    )


class RuntimeEnvError(RuntimeError):
    """Raised when the runtime environment is unsafe to boot."""


def collect_runtime_env_failures(*, production_only: bool = False) -> list[str]:
    try:
        production_mode = is_production(parse_runtime_env(os.getenv("AIW_RUNTIME_ENV")))
        synthetic_staging = parse_synthetic_staging(os.getenv("AIW_SYNTHETIC_STAGING"))
    except RuntimeModeConfigError as exc:
        return [str(exc)]
    if production_only and not production_mode:
        return []

    failures: list[str] = []
    bootstrap_auth_disabled = _falsey("AIW_BOOTSTRAP_AUTH_ENABLED")

    if _missing("AIW_DATABASE_URL"):
        failures.append("AIW_DATABASE_URL must be set")
    elif production_mode and not _postgres_url("AIW_DATABASE_URL"):
        failures.append("AIW_DATABASE_URL must be a Postgres URL when AIW_RUNTIME_ENV=production")

    if production_mode:
        runtime_user = (
            _url_user("AIW_DATABASE_URL")
            if _postgres_url("AIW_DATABASE_URL")
            else ""
        )
        if not runtime_user:
            failures.append(
                "AIW_DATABASE_URL must include a Postgres user when AIW_RUNTIME_ENV=production"
            )
        for name in ("AIW_DATABASE_OWNER_URL", "AIW_DATABASE_OWNER_PASSWORD"):
            if not _missing(name):
                failures.append(
                    f"{name} must not be set in a production runtime; "
                    "owner credentials are restricted to one-shot migration and provisioning tasks"
                )
        if os.getenv("AIW_DEPLOY_TIER", "").strip().lower() != "dedicated":
            failures.append("AIW_DEPLOY_TIER=dedicated must be set when AIW_RUNTIME_ENV=production")
        for name in (
            "AIW_DEDICATED_TENANT_ID",
            "AIW_DEDICATED_TENANT_SLUG",
            "AIW_DEDICATED_TENANT_DISPLAY_NAME",
        ):
            if _missing(name):
                failures.append(f"{name} must be set when AIW_RUNTIME_ENV=production")
        if not _falsey("AIW_DEV_PORTAL_ENABLED"):
            failures.append("AIW_DEV_PORTAL_ENABLED=false must be set when AIW_RUNTIME_ENV=production")
        if not bootstrap_auth_disabled:
            failures.append("AIW_BOOTSTRAP_AUTH_ENABLED=false must be set when AIW_RUNTIME_ENV=production")
        if os.getenv("AIW_SESSION_EXECUTOR_BACKEND", "").strip().lower() != "disabled":
            failures.append(
                "AIW_SESSION_EXECUTOR_BACKEND=disabled must be set when AIW_RUNTIME_ENV=production"
            )
        if _bootstrap_token_configured():
            failures.append(
                "AIW_AUTH_BOOTSTRAP_TOKEN and AIW_BOOTSTRAP_TOKEN must not be set when AIW_RUNTIME_ENV=production"
            )
        if not _truthy("AIW_MANAGED_SECRETS_ENABLED"):
            failures.append("AIW_MANAGED_SECRETS_ENABLED=true must be set when AIW_RUNTIME_ENV=production")
        if not _truthy("AIW_MANAGED_SECRETS_REQUIRED"):
            failures.append("AIW_MANAGED_SECRETS_REQUIRED=true must be set when AIW_RUNTIME_ENV=production")
        if _missing("AIW_MANAGED_SECRETS_REGION"):
            failures.append("AIW_MANAGED_SECRETS_REGION must be set when AIW_RUNTIME_ENV=production")
        if _missing("AIW_JWT_SIGNING_KEYS_SECRET_ID"):
            failures.append("AIW_JWT_SIGNING_KEYS_SECRET_ID must be set when AIW_RUNTIME_ENV=production")
        elif not _aws_secrets_manager_secret_arn("AIW_JWT_SIGNING_KEYS_SECRET_ID"):
            failures.append(
                "AIW_JWT_SIGNING_KEYS_SECRET_ID must be an AWS Secrets Manager secret ARN when AIW_RUNTIME_ENV=production"
            )
        if not _missing("AIW_JWT_SIGNING_KEYS"):
            failures.append("AIW_JWT_SIGNING_KEYS must not be set when AIW_RUNTIME_ENV=production")
        if _missing("AIW_ASSESSMENT_TOKEN_SECRET"):
            failures.append("AIW_ASSESSMENT_TOKEN_SECRET must be set when AIW_RUNTIME_ENV=production")
        elif not _hex_secret_64("AIW_ASSESSMENT_TOKEN_SECRET"):
            failures.append("AIW_ASSESSMENT_TOKEN_SECRET must be a 64-character hex secret")
        object_storage_backend = os.getenv("AIW_OBJECT_STORAGE_BACKEND", "").strip().lower()
        if object_storage_backend != "s3":
            failures.append("AIW_OBJECT_STORAGE_BACKEND=s3 must be set when AIW_RUNTIME_ENV=production")
        bucket = os.getenv("AIW_OBJECT_STORAGE_BUCKET", "").strip()
        if not bucket:
            failures.append("AIW_OBJECT_STORAGE_BUCKET must be set when AIW_RUNTIME_ENV=production")
        elif not _s3_bucket_name_valid(bucket):
            failures.append("AIW_OBJECT_STORAGE_BUCKET must be a valid S3 bucket name")
        if _missing("AIW_OBJECT_STORAGE_REGION"):
            failures.append("AIW_OBJECT_STORAGE_REGION must be set when AIW_RUNTIME_ENV=production")
        if _truthy("AIW_ALLOW_FIXTURE_TIMELINE"):
            failures.append("AIW_ALLOW_FIXTURE_TIMELINE must be false when AIW_RUNTIME_ENV=production")
        if _missing("AIW_REDIS_URL"):
            failures.append("AIW_REDIS_URL must be set when AIW_RUNTIME_ENV=production")
        analytics_disabled_for_synthetic_staging = (
            os.getenv("AIW_ANALYTICS_DELIVERY_MODE", "").strip().lower()
            == "disabled"
            and synthetic_staging
            and os.getenv("AIW_DEPLOY_TIER", "").strip().lower() == "dedicated"
        )
        if not analytics_disabled_for_synthetic_staging:
            try:
                AnalyticsDeliveryConfig.from_env()
            except AnalyticsDeliveryConfigError as exc:
                failures.append(str(exc))
    elif os.getenv("AIW_ANALYTICS_DELIVERY_MODE", "").strip():
        try:
            AnalyticsDeliveryConfig.from_env()
        except AnalyticsDeliveryConfigError as exc:
            failures.append(str(exc))

    if not bootstrap_auth_disabled and not _bootstrap_token_configured():
        failures.append("AIW_AUTH_BOOTSTRAP_TOKEN or AIW_BOOTSTRAP_TOKEN must be set")

    if not _jwt_signing_keys_configured():
        failures.append(
            "AIW_JWT_SIGNING_KEYS or AIW_JWT_SIGNING_KEYS_SECRET_ID must be set"
            f" — {JWT_SIGNING_KEYS_REMEDY}"
        )
    elif not _missing("AIW_JWT_SIGNING_KEYS"):
        try:
            raw_signing_keys = json.loads(os.environ["AIW_JWT_SIGNING_KEYS"])
        except json.JSONDecodeError:
            failures.append(
                "AIW_JWT_SIGNING_KEYS is unsafe: "
                f"jwt_signing_keys_malformed_json — {JWT_SIGNING_KEYS_REMEDY}"
            )
        else:
            if not isinstance(raw_signing_keys, dict):
                failures.append(
                    "AIW_JWT_SIGNING_KEYS is unsafe: "
                    f"jwt_signing_keys_not_an_object — {JWT_SIGNING_KEYS_REMEDY}"
                )
            else:
                signing_keys = {
                    str(key): str(value)
                    for key, value in raw_signing_keys.items()
                }
                try:
                    validate_jwt_signing_keys(
                        signing_keys=signing_keys,
                        active_kid=(
                            os.getenv("AIW_JWT_ACTIVE_KID", "v1").strip() or "v1"
                        ),
                    )
                except RuntimeError as exc:
                    failures.append(f"AIW_JWT_SIGNING_KEYS is unsafe: {exc}")

    provider = os.getenv("AIW_MODEL_PROVIDER", "litellm").strip().lower() or "litellm"
    supported_providers = {"litellm", "smoke"}
    if provider not in supported_providers:
        failures.append("AIW_MODEL_PROVIDER must be one of: litellm, smoke")
    allowed_model_ids = ", ".join(SUPPORTED_MODEL_IDS)
    for name in ("AIW_MODEL_CODESIGN", "AIW_MODEL_ASSISTANT", "AIW_MODEL_EVALUATOR", "AIW_MODEL_FEEDBACK_CHAT"):
        configured_model = os.getenv(name, "").strip()
        if configured_model and configured_model not in SUPPORTED_MODEL_IDS:
            failures.append(f"{name} must be one of: {allowed_model_ids}; got {configured_model!r}")
    if provider == "smoke" and smoke_provider_refused():
        failures.append(
            "AIW_SYNTHETIC_STAGING=true and AIW_DEPLOY_TIER=dedicated are required for "
            "AIW_MODEL_PROVIDER=smoke in production mode"
        )
    elif production_mode and provider != "litellm" and provider != "smoke":
        failures.append("AIW_MODEL_PROVIDER=litellm must be set when AIW_RUNTIME_ENV=production")
    if provider == "litellm":
        if _missing("AIW_LITELLM_BASE_URL"):
            failures.append("AIW_LITELLM_BASE_URL must be set when AIW_MODEL_PROVIDER=litellm")
        if _missing("AIW_LITELLM_API_KEY"):
            failures.append("AIW_LITELLM_API_KEY must be set when AIW_MODEL_PROVIDER=litellm")

    return failures


def enforce_production_runtime_env() -> None:
    """Fail closed at application boot (defense-in-depth).

    Reject invalid mode settings in every environment. In production, also
    raise :class:`RuntimeEnvError` if the environment is not safely hardened
    (default JWT/bootstrap/assessment secrets, dev portal enabled, managed secrets
    missing, etc.).

    The launch scripts, ECS task commands, and image ``CMD`` already run the
    ``validate_runtime_env`` CLI before uvicorn. Calling this from ``app.main``
    also covers direct uvicorn invocations and alternate launchers.
    """
    failures = collect_runtime_env_failures(production_only=True)
    if failures:
        raise RuntimeEnvError("; ".join(failures))
