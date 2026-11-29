from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app.core.runtime_guard import (
    RuntimeEnvError,
    collect_runtime_env_failures,
    enforce_production_runtime_env,
)
from scripts.validate_runtime_env import main


def _clear_runtime_env(monkeypatch) -> None:
    for key in (
        "AIW_DATABASE_URL",
        "AIW_BOOTSTRAP_TOKEN",
        "AIW_AUTH_BOOTSTRAP_TOKEN",
        "AIW_BOOTSTRAP_AUTH_ENABLED",
        "AIW_JWT_SIGNING_KEYS",
        "AIW_JWT_ACTIVE_KID",
        "AIW_JWT_SIGNING_KEYS_SECRET_ID",
        "AIW_ASSESSMENT_TOKEN_SECRET",
        "AIW_DATABASE_OWNER_URL",
        "AIW_DATABASE_OWNER_PASSWORD",
        "AIW_RUNTIME_ENV",
        "AIW_DEPLOY_TIER",
        "AIW_DEDICATED_TENANT_ID",
        "AIW_DEDICATED_TENANT_SLUG",
        "AIW_DEDICATED_TENANT_DISPLAY_NAME",
        "AIW_DEV_PORTAL_ENABLED",
        "AIW_MANAGED_SECRETS_ENABLED",
        "AIW_MANAGED_SECRETS_REQUIRED",
        "AIW_MANAGED_SECRETS_REGION",
        "AIW_OBJECT_STORAGE_BACKEND",
        "AIW_OBJECT_STORAGE_BUCKET",
        "AIW_OBJECT_STORAGE_REGION",
        "AIW_ANALYTICS_DELIVERY_MODE",
        "AIW_ANALYTICS_DELIVERY_URL",
        "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN",
        "AIW_MODEL_PROVIDER",
        "AIW_MODEL_CODESIGN",
        "AIW_MODEL_ASSISTANT",
        "AIW_MODEL_EVALUATOR",
        "AIW_MODEL_FEEDBACK_CHAT",
        "AIW_SYNTHETIC_STAGING",
        "AIW_LITELLM_BASE_URL",
        "AIW_LITELLM_API_KEY",
        "AIW_ALLOW_FIXTURE_TIMELINE",
        "AIW_REDIS_URL",
        "AIW_SESSION_EXECUTOR_BACKEND",
    ):
        monkeypatch.delenv(key, raising=False)


def _base_required_env(monkeypatch) -> None:
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://aiw_app:s@localhost:5433/aiw_demo")
    monkeypatch.setenv("AIW_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev")
    monkeypatch.setenv("AIW_JWT_SIGNING_KEYS", json.dumps({"v1": "d" * 64}))


def _production_litellm_env(monkeypatch) -> None:
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://aiw_app:s@db.example/aiw")
    monkeypatch.setenv("AIW_DEPLOY_TIER", "dedicated")
    monkeypatch.setenv("AIW_DEDICATED_TENANT_ID", "org_aiw-demo")
    monkeypatch.setenv("AIW_DEDICATED_TENANT_SLUG", "aiw-demo")
    monkeypatch.setenv("AIW_DEDICATED_TENANT_DISPLAY_NAME", "AIW Demo")
    monkeypatch.setenv("AIW_BOOTSTRAP_AUTH_ENABLED", "false")
    monkeypatch.setenv("AIW_DEV_PORTAL_ENABLED", "false")
    monkeypatch.setenv("AIW_MANAGED_SECRETS_ENABLED", "true")
    monkeypatch.setenv("AIW_MANAGED_SECRETS_REQUIRED", "true")
    monkeypatch.setenv("AIW_MANAGED_SECRETS_REGION", "us-east-1")
    monkeypatch.setenv(
        "AIW_JWT_SIGNING_KEYS_SECRET_ID",
        "arn:aws:secretsmanager:us-east-1:123456789012:secret:aiw/prod/jwt-signing-keys",
    )
    monkeypatch.setenv("AIW_ASSESSMENT_TOKEN_SECRET", "a" * 64)
    monkeypatch.setenv("AIW_OBJECT_STORAGE_BACKEND", "s3")
    monkeypatch.setenv("AIW_OBJECT_STORAGE_BUCKET", "aiw-operational-prod")
    monkeypatch.setenv("AIW_OBJECT_STORAGE_REGION", "us-east-1")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "http")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_URL", "https://analytics.example/ingest")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", "analytics-delivery-token")
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "litellm")
    monkeypatch.setenv("AIW_LITELLM_BASE_URL", "https://litellm.example/v1")
    monkeypatch.setenv("AIW_LITELLM_API_KEY", "sk-live")
    monkeypatch.setenv("AIW_REDIS_URL", "rediss://aiw-prod.cache.amazonaws.com:6379/0")
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "disabled")


def test_validate_runtime_env_rejects_unknown_model_provider(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _base_required_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "direct_openai")

    assert main() == 1


@pytest.mark.parametrize("setting", ["AIW_MODEL_EVALUATOR", "AIW_MODEL_FEEDBACK_CHAT"])
def test_validate_runtime_env_rejects_unknown_agent_model_override(monkeypatch, setting) -> None:
    _clear_runtime_env(monkeypatch)
    _base_required_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")
    monkeypatch.setenv(setting, "unknown/evaluator")

    failures = collect_runtime_env_failures()

    failure = next(item for item in failures if item.startswith(f"{setting} must be one of:"))
    assert "unknown/evaluator" in failure
    assert "gemini/gemini-3.7-flash" in failure
    assert "anthropic/claude-opus-4-6" in failure


@pytest.mark.parametrize(
    "signing_key",
    ["aiw-dev-signing-key-change-me-now", "too-short"],
)
def test_validate_runtime_env_rejects_unsafe_local_jwt_keys(monkeypatch, signing_key: str) -> None:
    _clear_runtime_env(monkeypatch)
    _base_required_env(monkeypatch)
    monkeypatch.setenv("AIW_JWT_SIGNING_KEYS", json.dumps({"v1": signing_key}))
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")

    assert main() == 1


def test_runtime_env_jwt_failure_includes_actionable_remedy(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _base_required_env(monkeypatch)
    monkeypatch.setenv(
        "AIW_JWT_SIGNING_KEYS",
        json.dumps({"v1": "aiw-dev-signing-key-change-me-now"}),
    )
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")

    jwt_failure = next(
        failure
        for failure in collect_runtime_env_failures()
        if failure.startswith("AIW_JWT_SIGNING_KEYS is unsafe:")
    )
    assert "jwt_signing_key_insecure_default:v1" in jwt_failure
    assert "set AIW_JWT_SIGNING_KEYS" in jwt_failure
    assert "openssl rand -hex 32" in jwt_failure


@pytest.mark.parametrize(
    ("raw_signing_keys", "error_code"),
    [
        ("not-json", "jwt_signing_keys_malformed_json"),
        ("[]", "jwt_signing_keys_not_an_object"),
    ],
)
def test_validate_runtime_env_cli_reports_structural_jwt_errors_with_remedy(
    raw_signing_keys: str,
    error_code: str,
) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("AIW_")
    }
    env.update(
        {
            "AIW_DATABASE_URL": "sqlite+pysqlite://",
            "AIW_BOOTSTRAP_TOKEN": "local-validator-test",
            "AIW_JWT_SIGNING_KEYS": raw_signing_keys,
            "AIW_MODEL_PROVIDER": "smoke",
        }
    )

    result = subprocess.run(
        [
            sys.executable,
            str(repo_root / "apps" / "api" / "scripts" / "validate_runtime_env.py"),
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert (
        f"runtime-env: FAIL (AIW_JWT_SIGNING_KEYS is unsafe: {error_code}"
        in result.stderr
    )
    assert "set AIW_JWT_SIGNING_KEYS" in result.stderr
    assert "openssl rand -hex 32" in result.stderr


def test_validate_runtime_env_accepts_synthetic_staging_without_external_analytics(
    monkeypatch,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", "true")
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "disabled")
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_URL", raising=False)
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", raising=False)

    assert main() == 0


@pytest.mark.parametrize(
    ("synthetic_staging", "deploy_tier"),
    (("false", "dedicated"), ("true", "shared")),
)
def test_validate_runtime_env_rejects_disabled_analytics_outside_synthetic_dedicated(
    monkeypatch,
    synthetic_staging: str,
    deploy_tier: str,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", synthetic_staging)
    monkeypatch.setenv("AIW_DEPLOY_TIER", deploy_tier)
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_MODE", "disabled")
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_URL", raising=False)
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", raising=False)

    assert main() == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AIW_DATABASE_OWNER_URL", "postgresql+psycopg://aiw_owner:s@db.example/aiw"),
        ("AIW_DATABASE_OWNER_PASSWORD", "s"),
    ],
)
def test_validate_runtime_env_rejects_owner_database_url_in_production_runtime(
    monkeypatch,
    capsys,
    name: str,
    value: str,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv(name, value)

    assert main() == 1
    assert f"{name} must not be set in a production runtime" in capsys.readouterr().err


def test_validate_runtime_env_rejects_production_without_redis_url(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.delenv("AIW_REDIS_URL", raising=False)

    assert main() == 1


@pytest.mark.parametrize("backend", ["docker", "local_subprocess", ""])
def test_validate_runtime_env_rejects_production_with_session_execution_enabled(
    monkeypatch,
    backend: str,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", backend)

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_dedicated_tier(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.delenv("AIW_DEPLOY_TIER", raising=False)

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_dedicated_tenant(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_DEDICATED_TENANT_SLUG", "")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_s3_object_storage(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_OBJECT_STORAGE_BACKEND", "disabled")

    assert main() == 1


def test_validate_runtime_env_rejects_production_invalid_s3_bucket(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_OBJECT_STORAGE_BUCKET", "AIW_Invalid_Bucket")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_object_storage_region(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_OBJECT_STORAGE_REGION", "")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_analytics_delivery(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_MODE", raising=False)

    assert main() == 1


def test_validate_runtime_env_rejects_production_insecure_analytics_delivery(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_ANALYTICS_DELIVERY_URL", "http://analytics.example/ingest")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_analytics_delivery_token(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.delenv("AIW_ANALYTICS_DELIVERY_BEARER_TOKEN", raising=False)

    assert main() == 1


def test_validate_runtime_env_rejects_production_database_url_without_user(
    monkeypatch,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://db.example/aiw")

    assert main() == 1


def test_validate_runtime_env_rejects_production_inline_jwt_keys(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_JWT_SIGNING_KEYS", '{"v1":"inline-prod-secret"}')

    assert main() == 1


def test_validate_runtime_env_rejects_production_bare_jwt_secret_id(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_JWT_SIGNING_KEYS_SECRET_ID", "aiw/prod/jwt-signing-keys")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_assessment_token_secret(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.delenv("AIW_ASSESSMENT_TOKEN_SECRET", raising=False)

    assert main() == 1


def test_validate_runtime_env_rejects_production_weak_assessment_token_secret(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_ASSESSMENT_TOKEN_SECRET", "weak-secret")

    assert main() == 1


def test_validate_runtime_env_rejects_production_bootstrap_token_env(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev")

    assert main() == 1


def test_validate_runtime_env_rejects_production_with_dev_portal_enabled(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_DEV_PORTAL_ENABLED", "true")

    assert main() == 1


def test_validate_runtime_env_rejects_production_fixture_timeline(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_ALLOW_FIXTURE_TIMELINE", "true")

    assert main() == 1


def test_validate_runtime_env_rejects_production_with_bootstrap_auth_enabled(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_BOOTSTRAP_AUTH_ENABLED", "true")

    assert main() == 1


def test_validate_runtime_env_rejects_production_without_managed_secrets(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_MANAGED_SECRETS_REQUIRED", "false")

    assert main() == 1


def test_validate_runtime_env_rejects_production_smoke_provider(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")

    assert main() == 1


def test_validate_runtime_env_accepts_production_smoke_for_synthetic_staging(
    monkeypatch,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")
    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", "true")
    monkeypatch.delenv("AIW_LITELLM_BASE_URL")
    monkeypatch.delenv("AIW_LITELLM_API_KEY")

    assert main() == 0


def test_validate_runtime_env_rejects_production_smoke_on_shared_tier(
    monkeypatch,
) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_DEPLOY_TIER", "shared")
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "smoke")
    monkeypatch.setenv("AIW_SYNTHETIC_STAGING", "true")
    monkeypatch.delenv("AIW_LITELLM_BASE_URL")
    monkeypatch.delenv("AIW_LITELLM_API_KEY")

    failures = collect_runtime_env_failures()

    assert (
        "AIW_SYNTHETIC_STAGING=true and AIW_DEPLOY_TIER=dedicated are "
        "required for AIW_MODEL_PROVIDER=smoke in production mode"
        in failures
    )


def test_validate_runtime_env_rejects_production_unknown_model_provider(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    monkeypatch.setenv("AIW_MODEL_PROVIDER", "direct_openai")

    assert main() == 1


# ---------------------------------------------------------------------------
# In-app production boot guard (defense-in-depth).
# Launch scripts, ECS task commands, and the image CMD run
# validate_runtime_env.py before uvicorn. A direct uvicorn invocation or
# alternate orchestrator can still bypass those launchers, so
# enforce_production_runtime_env keeps the production guard in the app while
# remaining a no-op outside production.
# ---------------------------------------------------------------------------


def test_enforce_production_runtime_env_raises_on_unsafe_production(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    # Dev defaults: sqlite DB, no managed secrets, dev portal still on.
    monkeypatch.setenv("AIW_DATABASE_URL", "sqlite+pysqlite:///./aiw.db")
    with pytest.raises(RuntimeEnvError) as excinfo:
        enforce_production_runtime_env()
    assert "AIW_RUNTIME_ENV=production" in str(excinfo.value)


def test_enforce_production_runtime_env_passes_on_hardened_production(monkeypatch) -> None:
    _clear_runtime_env(monkeypatch)
    _production_litellm_env(monkeypatch)
    enforce_production_runtime_env()


def test_app_main_wires_production_boot_guard() -> None:
    main_py = Path(__file__).resolve().parents[1] / "app" / "main.py"
    content = main_py.read_text(encoding="utf-8")
    assert "enforce_production_runtime_env" in content
    # Boot logic lives in the app package: main.py must import the guard from
    # app.core, not reach into the scripts/ tooling namespace package.
    assert "from app.core.runtime_guard import" in content
    assert "scripts.validate_runtime_env" not in content
