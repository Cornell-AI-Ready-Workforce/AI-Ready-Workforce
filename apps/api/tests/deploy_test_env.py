import json
from pathlib import Path

import pytest


ACCOUNT_ID = "210987654321"
REGION = "us-east-1"


DEPLOY_VALUES = {
    "AIW_LEGACY_DOCUMENT_ACCENT": "legacy_red",
    "AIW_OPEN_ENTRY_ORG_SLUG": "synthetic-tryout",
    "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN": "operators.example.test",
    "AIW_STUDY_COMPLETION_CODE": "F000000001",
    "AIW_STUDY_COMPLETION_REDIRECT_URL": "https://survey.example.test/jfe/form/SV_TEST_FIXTURE",
    "AIW_STUDY_ENTRY_RUN_ID": "11111111-2222-4333-8444-555555555555",
    "AIW_STUDY_ENTRY_TENANT_ID": "org_synthetic-study",
    "AIW_STUDY_SCORING_UNIT_SHA256": "a" * 64,
}


def rendered_api() -> str:
    return json.dumps({"containerDefinitions": [{
        "name": "api", "image": "fresh",
        "environment": [{"name": k, "value": v} for k, v in DEPLOY_VALUES.items()],
    }]})


def replace_env_value(env_file: Path, key: str, value: str) -> None:
    lines = [
        f"{key}={value}" if line.startswith(f"{key}=") else line
        for line in env_file.read_text().splitlines()
    ]
    env_file.write_text("\n".join(lines))


def use_empty_fast_lane_env(monkeypatch, tmp_path):
    env_file = tmp_path / "empty-fast-lane.env"
    env_file.touch()
    monkeypatch.setenv("AIW_FAST_LANE_ENV_FILE", str(env_file))


@pytest.fixture
def fake_fast_lane_account(monkeypatch, tmp_path):
    use_empty_fast_lane_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AIW_AWS_ACCOUNT_ID", "123456789012")
    for name, value in DEPLOY_VALUES.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def fake_deploy_values(monkeypatch):
    for key, value in DEPLOY_VALUES.items():
        monkeypatch.setenv(key, value)


def _secret(name: str) -> str:
    return (
        f"arn:aws:secretsmanager:{REGION}:{ACCOUNT_ID}:"
        f"secret:aiw/staging/{name}-a1B2c3"
    )


def _runtime_environment(application_name: str) -> dict[str, str]:
    values = {
        "AIW_RUNTIME_ENV": "production",
        "AIW_DATABASE_APPLICATION_NAME": application_name,
        "AIW_DEPLOY_TIER": "dedicated",
        "AIW_GIT_SHA": "previous-release",
        "AIW_BUILD_ID": "previous-build",
        "AIW_SYNTHETIC_STAGING": "true",
        "AIW_DEDICATED_TENANT_ID": "org_aiw-demo",
        "AIW_DEDICATED_TENANT_SLUG": "aiw-demo",
        "AIW_DEDICATED_TENANT_DISPLAY_NAME": "AIW Demo",
        "AIW_DEV_PORTAL_ENABLED": "false",
        "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
        "AIW_MANAGED_SECRETS_ENABLED": "true",
        "AIW_MANAGED_SECRETS_REQUIRED": "true",
        "AIW_MANAGED_SECRETS_REGION": REGION,
        "AIW_JWT_SIGNING_KEYS_SECRET_ID": _secret("jwt-signing-keys"),
        "AIW_MODEL_PROVIDER": "litellm",
        "AIW_LITELLM_BASE_URL": "https://litellm.aiw.test/v1",
        "AIW_SESSION_ARTIFACTS_DIR": "/tmp/session_artifacts",
        "AIW_OBJECT_STORAGE_BACKEND": "s3",
        "AIW_OBJECT_STORAGE_BUCKET": "aiw-staging-operations-210987654321",
        "AIW_OBJECT_STORAGE_REGION": REGION,
        "AIW_ANALYTICS_DELIVERY_MODE": "disabled",
        "AIW_APP_BASE_URL": "https://app.aiw.test",
    }
    return values


def _runtime_secrets(*, api: bool) -> dict[str, str]:
    values = {
        "AIW_DATABASE_URL": _secret("database-url"),
        "AIW_LITELLM_API_KEY": _secret("litellm-api-key"),
        "AIW_ASSESSMENT_TOKEN_SECRET": _secret(
            "assessment-token-secret"
        ),
        "AIW_REDIS_URL": _secret("redis-url"),
    }
    if api:
        values.update(
            {
                "AIW_PLATFORM_OPERATOR_EMAILS": _secret(
                    "platform-operator-emails"
                ),
                "AIW_PLATFORM_OPERATOR_PASSWORD": _secret(
                    "platform-operator-password"
                ),
            }
        )
    return values
