#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[3]
# The staging workflow runs this file with bare Python.
if str(ROOT_DIR / "apps" / "api") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "apps" / "api"))

from scripts.aws_deploy_env_file import (
    API_TEMPLATE_ENVIRONMENT_NAMES,
    AwsServiceReleaseEnvError as AwsServiceReleaseEnvError,
    api_sign_on_values,
    load_env_deviations,
    write_env_file as write_env_file,
)


AWS_ACCOUNT_ID_PATTERN = re.compile(r"^\d{12}$")
AWS_REGION_PATTERN = re.compile(r"^[a-z]{2}-[a-z]+-\d$")
GIT_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
RELEASE_TAG_PATTERN = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
ECR_IMAGE_PATTERN = re.compile(
    r"^(?P<account>\d{12})\.dkr\.ecr\."
    r"(?P<region>[a-z0-9-]+)\.amazonaws\.com/"
    r"(?P<repository>[a-z0-9][a-z0-9._/-]*)"
    r":(?P<tag>[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})$"
)

SERVICE_CONTRACTS = {
    "api": ("aiw-dedicated-api", "aiw-api"),
    "worker": ("aiw-dedicated-worker", "aiw-api"),
    "app": ("aiw-dedicated-app", "aiw-app"),
}
RUNTIME_ENV_TO_RENDER_ENV = {
    "AIW_SYNTHETIC_STAGING": "AIW_SYNTHETIC_STAGING",
    "AIW_DEDICATED_TENANT_ID": "AIW_DEDICATED_TENANT_ID",
    "AIW_DEDICATED_TENANT_SLUG": "AIW_DEDICATED_TENANT_SLUG",
    "AIW_DEDICATED_TENANT_DISPLAY_NAME": (
        "AIW_DEDICATED_TENANT_DISPLAY_NAME"
    ),
    "AIW_JWT_SIGNING_KEYS_SECRET_ID": "AIW_JWT_SIGNING_KEYS_SECRET_ARN",
    "AIW_MODEL_PROVIDER": "AIW_MODEL_PROVIDER",
    "AIW_LITELLM_BASE_URL": "AIW_LITELLM_BASE_URL",
    "AIW_OBJECT_STORAGE_BUCKET": "AIW_OBJECT_STORAGE_BUCKET",
    "AIW_EMAIL_PROVIDER": "AIW_EMAIL_PROVIDER",
    "AIW_EMAIL_FROM": "AIW_EMAIL_FROM",
    "AIW_APP_BASE_URL": "AIW_APP_BASE_URL",
}
API_ENV_TO_RENDER_ENV = {
    "AIW_RAW_CONTENT_RETENTION_FLOOR": "AIW_RAW_CONTENT_RETENTION_FLOOR",
}
APP_ENV_TO_RENDER_ENV = {
    "AIW_API_BASE_URL": "AIW_API_BASE_URL",
    "AIW_APP_BASE_DOMAIN": "AIW_APP_BASE_DOMAIN",
    "NEXT_PUBLIC_AIW_APP_BASE_URL": "NEXT_PUBLIC_AIW_APP_BASE_URL",
}
API_SECRET_TO_RENDER_ENV = {
    "AIW_DATABASE_URL": "AIW_DATABASE_URL_SECRET_ARN",
    "AIW_LITELLM_API_KEY": "AIW_LITELLM_API_KEY_SECRET_ARN",
    "AIW_ASSESSMENT_TOKEN_SECRET": (
        "AIW_ASSESSMENT_TOKEN_SECRET_SECRET_ARN"
    ),
    "AIW_PLATFORM_OPERATOR_EMAILS": (
        "AIW_PLATFORM_OPERATOR_EMAILS_SECRET_ARN"
    ),
    "AIW_PLATFORM_OPERATOR_PASSWORD": (
        "AIW_PLATFORM_OPERATOR_PASSWORD_SECRET_ARN"
    ),
    "AIW_REDIS_URL": "AIW_REDIS_URL_SECRET_ARN",
}
APP_SECRET_TO_RENDER_ENV = {
    "AIW_SESSION_BINDING_SECRET": "AIW_SESSION_BINDING_SECRET_SECRET_ARN",
}
# Retired names a deployed task may still hold; never carried into the release env.
RETIRED_API_SECRET_NAMES = frozenset({"AIW_ROLE_CONTEXT_CONSENT_TEXT"})
RETIRED_ENVIRONMENT_NAMES = frozenset({"AIW_SESSION_EXECUTOR_BACKEND"})
SECRET_RESOURCE_BY_NAME = {
    "AIW_JWT_SIGNING_KEYS_SECRET_ID": "jwt-signing-keys",
    "AIW_DATABASE_URL": "database-url",
    "AIW_LITELLM_API_KEY": "litellm-api-key",
    "AIW_ASSESSMENT_TOKEN_SECRET": "assessment-token-secret",
    "AIW_PLATFORM_OPERATOR_EMAILS": "platform-operator-emails",
    "AIW_PLATFORM_OPERATOR_PASSWORD": "platform-operator-password",
    "AIW_REDIS_URL": "redis-url",
    "AIW_SESSION_BINDING_SECRET": "session-binding-secret",
}
RUNTIME_FIXED_ENVIRONMENT = {
    "AIW_RUNTIME_ENV": "production",
    "AIW_DEPLOY_TIER": "dedicated",
    "AIW_DEV_PORTAL_ENABLED": "false",
    "AIW_BOOTSTRAP_AUTH_ENABLED": "false",
    "AIW_MANAGED_SECRETS_ENABLED": "true",
    "AIW_MANAGED_SECRETS_REQUIRED": "true",
    "AIW_SESSION_ARTIFACTS_DIR": "/tmp/session_artifacts",
    "AIW_OBJECT_STORAGE_BACKEND": "s3",
    "AIW_ANALYTICS_DELIVERY_MODE": "disabled",
}
RELEASE_ENVIRONMENT_NAMES = frozenset({"AIW_GIT_SHA", "AIW_BUILD_ID", "AIW_RELEASE_TAG"})
# Worker concurrency and pool sizing live in the worker task-definition
# template; allowed on the deployed worker task, never carried or required.
WORKER_TEMPLATE_ENVIRONMENT_NAMES = frozenset(
    {
        "AIW_WORKER_CONCURRENCY",
        "AIW_DATABASE_POOL_SIZE",
        "AIW_DATABASE_MAX_OVERFLOW",
    }
)
# Telemetry names in the API, worker and app task templates,
# with AIW_RUNTIME_ENV for app; allowed there, never carried or required.
TELEMETRY_TEMPLATE_ENVIRONMENT_NAMES = frozenset(
    {"AIW_TELEMETRY_ENABLED", "AIW_TELEMETRY_OTLP_ENDPOINT", "AIW_RUNTIME_ENV"}
)
# LiteLLM's local cost map switch lives in the api and worker templates;
# allowed on those deployed tasks, never carried or required.
LITELLM_TEMPLATE_ENVIRONMENT_NAMES = frozenset({"LITELLM_LOCAL_MODEL_COST_MAP"})


@dataclass(frozen=True)
class CurrentServiceTask:
    service: str
    family: str
    container: dict[str, Any]
    environment: dict[str, str]
    secrets: dict[str, str]
    execution_role_arn: str
    task_role_arn: str
    log_group: str


def derive_service_release_env(
    *,
    api_task_definition: Path,
    worker_task_definition: Path,
    app_task_definition: Path,
    aws_account_id: str,
    aws_region: str,
    api_image: str,
    app_image: str,
    git_sha: str,
    build_id: str,
    ses_identity_arn: str,
    release_tag: str = "",
    env_deviations: Path | None = None,
) -> dict[str, str]:
    if len(release_tag.splitlines()) > 1:
        raise AwsServiceReleaseEnvError("multiple annotated release tags point at the release commit")
    if release_tag and RELEASE_TAG_PATTERN.fullmatch(release_tag) is None:
        raise AwsServiceReleaseEnvError("--release-tag must be empty or an exact vMAJOR.MINOR.PATCH tag")
    _validate_release_inputs(
        aws_account_id=aws_account_id,
        aws_region=aws_region,
        api_image=api_image,
        app_image=app_image,
        git_sha=git_sha,
        build_id=build_id,
    )
    tasks = {
        "api": _load_current_task(
            api_task_definition,
            service="api",
            account_id=aws_account_id,
            region=aws_region,
        ),
        "worker": _load_current_task(
            worker_task_definition,
            service="worker",
            account_id=aws_account_id,
            region=aws_region,
        ),
        "app": _load_current_task(
            app_task_definition,
            service="app",
            account_id=aws_account_id,
            region=aws_region,
        ),
    }
    deviations = load_env_deviations(env_deviations, SERVICE_CONTRACTS)
    _validate_current_tasks(
        tasks,
        account_id=aws_account_id,
        region=aws_region,
        deviations=deviations,
    )

    api = tasks["api"]
    worker = tasks["worker"]
    app = tasks["app"]
    values = {
        "AIW_AWS_ACCOUNT_ID": aws_account_id,
        "AIW_AWS_REGION": aws_region,
        "AIW_API_IMAGE": api_image,
        "AIW_APP_IMAGE": app_image,
        "AIW_GIT_SHA": git_sha,
        "AIW_BUILD_ID": build_id,
        "AIW_RELEASE_TAG": release_tag,
        "AIW_SES_IDENTITY_ARN": ses_identity_arn,
        "AIW_ECS_EXECUTION_ROLE_ARN": api.execution_role_arn,
        "AIW_ECS_TASK_ROLE_ARN": worker.task_role_arn,
        **api_sign_on_values(api.task_role_arn, aws_account_id),
        "AIW_APP_TASK_ROLE_ARN": app.task_role_arn,
        "AIW_API_AWSLOGS_GROUP": api.log_group,
        "AIW_WORKER_AWSLOGS_GROUP": worker.log_group,
        "AIW_APP_AWSLOGS_GROUP": app.log_group,
    }
    _copy_values(values, api.environment, RUNTIME_ENV_TO_RENDER_ENV)
    _copy_values(values, api.environment, API_ENV_TO_RENDER_ENV)
    _copy_values(values, app.environment, APP_ENV_TO_RENDER_ENV)
    _copy_values(values, api.secrets, API_SECRET_TO_RENDER_ENV)
    _copy_values(values, app.secrets, APP_SECRET_TO_RENDER_ENV)
    if values["AIW_MODEL_PROVIDER"] == "smoke":
        values.pop("AIW_LITELLM_BASE_URL", None)
        values.pop("AIW_LITELLM_API_KEY_SECRET_ARN", None)
    if deviations:
        values["AIW_SERVICE_ENV_DEVIATIONS"] = json.dumps([
            {
                "service": service, "name": name, "action": action,
                **({"value": tasks[service].environment[name]} if action == "carry" else {}),
            }
            for service, names in sorted(deviations.items())
            for name, action in sorted(names.items())
        ])
    return dict(sorted(values.items()))


def _copy_values(
    destination: dict[str, str],
    source: dict[str, str],
    mapping: dict[str, str],
) -> None:
    for source_name, destination_name in mapping.items():
        if source_name in source:
            destination[destination_name] = source[source_name]


def _validate_release_inputs(
    *,
    aws_account_id: str,
    aws_region: str,
    api_image: str,
    app_image: str,
    git_sha: str,
    build_id: str,
) -> None:
    if AWS_ACCOUNT_ID_PATTERN.fullmatch(aws_account_id) is None:
        raise AwsServiceReleaseEnvError(
            "--aws-account-id must be a 12-digit AWS account id"
        )
    if AWS_REGION_PATTERN.fullmatch(aws_region) is None:
        raise AwsServiceReleaseEnvError(
            "--aws-region must look like an AWS region, for example us-east-1"
        )
    if GIT_SHA_PATTERN.fullmatch(git_sha) is None:
        raise AwsServiceReleaseEnvError(
            "--git-sha must be the exact 40-character lowercase git SHA"
        )
    if not build_id.strip() or any(char in build_id for char in "\r\n"):
        raise AwsServiceReleaseEnvError(
            "--build-id must be a nonempty single-line release identifier"
        )
    _validate_image(
        api_image,
        flag="--api-image",
        repository="aiw-api",
        account_id=aws_account_id,
        region=aws_region,
        expected_tag=git_sha,
    )
    _validate_image(
        app_image,
        flag="--app-image",
        repository="aiw-app",
        account_id=aws_account_id,
        region=aws_region,
        expected_tag=git_sha,
    )


def _validate_image(
    image: str,
    *,
    flag: str,
    repository: str,
    account_id: str,
    region: str,
    expected_tag: str | None,
) -> None:
    match = ECR_IMAGE_PATTERN.fullmatch(image)
    if match is None:
        raise AwsServiceReleaseEnvError(
            f"{flag} must be a tagged private ECR image reference"
        )
    if match.group("account") != account_id:
        raise AwsServiceReleaseEnvError(
            f"{flag} account must match --aws-account-id"
        )
    if match.group("region") != region:
        raise AwsServiceReleaseEnvError(
            f"{flag} region must match --aws-region"
        )
    if match.group("repository") != repository:
        raise AwsServiceReleaseEnvError(
            f"{flag} repository must be exactly {repository}"
        )
    tag = match.group("tag")
    if tag == "latest":
        raise AwsServiceReleaseEnvError(f"{flag} must not use latest")
    if expected_tag is not None and tag != expected_tag:
        raise AwsServiceReleaseEnvError(
            f"{flag} tag must exactly match --git-sha"
        )


def _load_current_task(
    path: Path,
    *,
    service: str,
    account_id: str,
    region: str,
) -> CurrentServiceTask:
    try:
        root = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AwsServiceReleaseEnvError(
            f"{service} task definition file not found: {path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise AwsServiceReleaseEnvError(
            f"{service} task definition is invalid JSON: {exc.msg}"
        ) from exc
    document = root.get("taskDefinition") if isinstance(root, dict) else None
    if not isinstance(document, dict):
        raise AwsServiceReleaseEnvError(
            f"{service} input must be an ECS describe-task-definition response"
        )
    family, repository = SERVICE_CONTRACTS[service]
    if document.get("family") != family:
        raise AwsServiceReleaseEnvError(
            f"{service} family must be exactly {family}"
        )
    expected_task_arn_prefix = (
        f"arn:aws:ecs:{region}:{account_id}:task-definition/{family}:"
    )
    task_arn = document.get("taskDefinitionArn")
    if not isinstance(task_arn, str) or not task_arn.startswith(
        expected_task_arn_prefix
    ):
        raise AwsServiceReleaseEnvError(
            f"{service} taskDefinitionArn must match account, region, and family"
        )
    revision = document.get("revision")
    if not isinstance(revision, int) or task_arn != (
        f"{expected_task_arn_prefix}{revision}"
    ):
        raise AwsServiceReleaseEnvError(
            f"{service} taskDefinitionArn revision must match revision"
        )
    if document.get("status") != "ACTIVE":
        raise AwsServiceReleaseEnvError(
            f"{service} task definition status must be ACTIVE"
        )
    containers = document.get("containerDefinitions")
    if not isinstance(containers, list):
        raise AwsServiceReleaseEnvError(
            f"{service} containerDefinitions must be a list"
        )
    matching = [
        item
        for item in containers
        if isinstance(item, dict) and item.get("name") == service
    ]
    if len(matching) != 1:
        raise AwsServiceReleaseEnvError(
            f"{service} task must contain exactly one {service} container"
        )
    container = matching[0]
    image = container.get("image")
    if not isinstance(image, str):
        raise AwsServiceReleaseEnvError(
            f"{service} container image must be a string"
        )
    _validate_image(
        image,
        flag=f"{service} current image",
        repository=repository,
        account_id=account_id,
        region=region,
        expected_tag=None,
    )
    environment = _named_values(
        container.get("environment"),
        service=service,
        field="environment",
        value_key="value",
    )
    secrets = _named_values(
        container.get("secrets"),
        service=service,
        field="secrets",
        value_key="valueFrom",
    )
    log_configuration = container.get("logConfiguration")
    if not isinstance(log_configuration, dict) or (
        log_configuration.get("logDriver") != "awslogs"
    ):
        raise AwsServiceReleaseEnvError(
            f"{service} log driver must be awslogs"
        )
    options = log_configuration.get("options")
    if not isinstance(options, dict) or options.get("awslogs-region") != region:
        raise AwsServiceReleaseEnvError(
            f"{service} awslogs region must match --aws-region"
        )
    log_group = options.get("awslogs-group")
    if not isinstance(log_group, str) or not log_group:
        raise AwsServiceReleaseEnvError(
            f"{service} awslogs group must be nonempty"
        )
    if options.get("awslogs-stream-prefix") != service:
        raise AwsServiceReleaseEnvError(
            f"{service} awslogs stream prefix must be exactly {service}"
        )
    execution_role = document.get("executionRoleArn")
    task_role = document.get("taskRoleArn")
    if not isinstance(execution_role, str) or not isinstance(task_role, str):
        raise AwsServiceReleaseEnvError(
            f"{service} executionRoleArn and taskRoleArn must be strings"
        )
    return CurrentServiceTask(
        service=service,
        family=family,
        container=container,
        environment=environment,
        secrets=secrets,
        execution_role_arn=execution_role,
        task_role_arn=task_role,
        log_group=log_group,
    )


def _named_values(
    value: Any,
    *,
    service: str,
    field: str,
    value_key: str,
) -> dict[str, str]:
    if not isinstance(value, list):
        raise AwsServiceReleaseEnvError(f"{service} {field} must be a list")
    result: dict[str, str] = {}
    for item in value:
        if not isinstance(item, dict):
            raise AwsServiceReleaseEnvError(
                f"{service} {field} entries must be objects"
            )
        name = item.get("name")
        item_value = item.get(value_key)
        if not isinstance(name, str) or not isinstance(item_value, str):
            raise AwsServiceReleaseEnvError(
                f"{service} {field} entries must contain string name and {value_key}"
            )
        if name in result:
            raise AwsServiceReleaseEnvError(
                f"{service} {field} contains duplicate {name}"
            )
        result[name] = item_value
    return result


def _validate_current_tasks(
    tasks: dict[str, CurrentServiceTask],
    *,
    account_id: str,
    region: str,
    deviations: dict[str, dict[str, str]],
) -> None:
    api = tasks["api"]
    worker = tasks["worker"]
    app = tasks["app"]
    role_prefix = f"arn:aws:iam::{account_id}:role/aiw-staging"
    expected_execution_role = f"{role_prefix}-runtime-execution"
    expected_runtime_task_role = f"{role_prefix}-runtime-task"
    expected_app_task_role = f"{role_prefix}-app-task"
    if any(
        task.execution_role_arn != expected_execution_role
        for task in tasks.values()
    ):
        raise AwsServiceReleaseEnvError(
            "api, worker, and app execution roles must be the exact staging runtime execution role"
        )
    if worker.task_role_arn != expected_runtime_task_role or (
        api.task_role_arn not in (expected_runtime_task_role, f"{role_prefix}-api-task")
    ):
        raise AwsServiceReleaseEnvError(
            "the worker must use the staging runtime task role; the api must use it or the api task role"
        )
    if app.task_role_arn != expected_app_task_role:
        raise AwsServiceReleaseEnvError(
            "app task role must be the exact staging app task role"
        )
    if api.container["image"] != worker.container["image"]:
        raise AwsServiceReleaseEnvError(
            "api and worker current images must be identical"
        )

    shared_environment = set(RUNTIME_ENV_TO_RENDER_ENV)
    for name in sorted(shared_environment):
        if api.environment.get(name) != worker.environment.get(name):
            raise AwsServiceReleaseEnvError(
                f"api and worker environment {name} must match"
            )
    provider = api.environment.get("AIW_MODEL_PROVIDER")
    if provider not in {"litellm", "smoke"}:
        raise AwsServiceReleaseEnvError(
            "AIW_MODEL_PROVIDER must be exactly litellm or smoke"
        )
    if api.environment.get("AIW_EMAIL_PROVIDER") != "ses":
        raise AwsServiceReleaseEnvError(
            "AIW_EMAIL_PROVIDER must be exactly ses"
        )
    _validate_environment_contracts(tasks, provider=provider, region=region, deviations=deviations)
    _validate_secret_contracts(tasks, provider=provider)
    if app.environment.get("AIW_APP_BASE_URL") != api.environment.get(
        "AIW_APP_BASE_URL"
    ):
        raise AwsServiceReleaseEnvError(
            "app and runtime AIW_APP_BASE_URL values must match"
        )
    if app.environment.get("NEXT_PUBLIC_AIW_APP_BASE_URL") != (
        app.environment.get("AIW_APP_BASE_URL")
    ):
        raise AwsServiceReleaseEnvError(
            "NEXT_PUBLIC_AIW_APP_BASE_URL must match AIW_APP_BASE_URL"
        )

    shared_secret_names = {
        "AIW_DATABASE_URL",
        "AIW_ASSESSMENT_TOKEN_SECRET",
        "AIW_REDIS_URL",
    }
    if provider == "litellm":
        shared_secret_names.add("AIW_LITELLM_API_KEY")
    for name in sorted(shared_secret_names):
        if api.secrets.get(name) != worker.secrets.get(name):
            raise AwsServiceReleaseEnvError(
                f"api and worker secret ARN {name} must match"
            )
    secret_values = {
        **api.secrets,
        **app.secrets,
        "AIW_JWT_SIGNING_KEYS_SECRET_ID": api.environment.get(
            "AIW_JWT_SIGNING_KEYS_SECRET_ID", ""
        ),
    }
    for name, resource_name in SECRET_RESOURCE_BY_NAME.items():
        if name == "AIW_LITELLM_API_KEY" and provider == "smoke":
            continue
        value = secret_values.get(name)
        expected_arn = (
            f"arn:aws:secretsmanager:{region}:{account_id}:"
            f"secret:aiw/staging/{resource_name}"
        )
        if not isinstance(value, str) or re.fullmatch(
            rf"{re.escape(expected_arn)}-[A-Za-z0-9]{{6}}",
            value,
        ) is None:
            raise AwsServiceReleaseEnvError(
                f"{name} must be the expected staging Secrets Manager ARN"
            )


def _validate_environment_contracts(
    tasks: dict[str, CurrentServiceTask],
    *,
    provider: str,
    region: str,
    deviations: dict[str, dict[str, str]],
) -> None:
    runtime_fixed = {
        **RUNTIME_FIXED_ENVIRONMENT,
        "AIW_MANAGED_SECRETS_REGION": region,
        "AIW_OBJECT_STORAGE_REGION": region,
        "AIW_SES_REGION": region,
    }
    runtime_dynamic = set(RUNTIME_ENV_TO_RENDER_ENV)
    if provider == "smoke":
        runtime_dynamic.remove("AIW_LITELLM_BASE_URL")
    service_contracts = {
        "api": (
            {
                **runtime_fixed,
                "AIW_DATABASE_APPLICATION_NAME": "aiw-api",
                "AIW_TRUSTED_PROXY_HOPS": "1",
            },
            runtime_dynamic | set(API_ENV_TO_RENDER_ENV),
        ),
        "worker": (
            {
                **runtime_fixed,
                "AIW_DATABASE_APPLICATION_NAME": "aiw-worker",
                "AIW_CLOUDWATCH_METRICS_ENABLED": "true",
            },
            runtime_dynamic,
        ),
        "app": (
            {"NODE_ENV": "production", "HOSTNAME": "0.0.0.0"},
            set(APP_ENV_TO_RENDER_ENV) | {"AIW_APP_BASE_URL"},
        ),
    }
    for service, (fixed, dynamic) in service_contracts.items():
        environment = tasks[service].environment
        expected_names = set(fixed) | dynamic
        allowed_names = expected_names | RELEASE_ENVIRONMENT_NAMES
        if service == "api":
            allowed_names |= API_TEMPLATE_ENVIRONMENT_NAMES
        if service == "worker":
            allowed_names |= WORKER_TEMPLATE_ENVIRONMENT_NAMES
        allowed_names |= TELEMETRY_TEMPLATE_ENVIRONMENT_NAMES
        if service == "app":
            allowed_names.add("AIW_WAIT_FILM_ALIASES")
        if service in {"api", "worker"}:
            allowed_names |= LITELLM_TEMPLATE_ENVIRONMENT_NAMES | {"AIW_LEGACY_DOCUMENT_ACCENT"} | RETIRED_ENVIRONMENT_NAMES
        for name in deviations.get(service, {}):
            if name in tasks[service].secrets or name in SECRET_RESOURCE_BY_NAME:
                raise AwsServiceReleaseEnvError(f"{service} env deviation {name} is a secret")
            if name in allowed_names:
                raise AwsServiceReleaseEnvError(f"{service} env deviation {name} is contract-owned")
            if name not in environment:
                raise AwsServiceReleaseEnvError(f"{service} env deviation {name} is not present in the live environment")
        _validate_exact_names(
            environment,
            expected=expected_names,
            allowed=allowed_names | set(deviations.get(service, {})),
            service=service,
            field="environment",
        )
        for name in sorted(expected_names):
            if not environment[name].strip():
                raise AwsServiceReleaseEnvError(
                    f"{service} environment {name} must be nonempty"
                )
        for name, expected_value in fixed.items():
            if environment[name] != expected_value:
                raise AwsServiceReleaseEnvError(
                    f"{service} environment {name} must be exactly {expected_value}"
                )


def _validate_secret_contracts(
    tasks: dict[str, CurrentServiceTask],
    *,
    provider: str,
) -> None:
    api_secrets = set(API_SECRET_TO_RENDER_ENV)
    worker_secrets = {
        "AIW_DATABASE_URL",
        "AIW_LITELLM_API_KEY",
        "AIW_ASSESSMENT_TOKEN_SECRET",
        "AIW_REDIS_URL",
    }
    if provider == "smoke":
        api_secrets.remove("AIW_LITELLM_API_KEY")
        worker_secrets.remove("AIW_LITELLM_API_KEY")
    expected = {
        "api": api_secrets,
        "worker": worker_secrets,
        "app": set(APP_SECRET_TO_RENDER_ENV),
    }
    for service, expected_names in expected.items():
        allowed_names = set(expected_names)
        if service == "api":
            allowed_names |= RETIRED_API_SECRET_NAMES
        _validate_exact_names(
            tasks[service].secrets,
            expected=expected_names,
            allowed=allowed_names,
            service=service,
            field="secrets",
        )


def _validate_exact_names(
    values: dict[str, str],
    *,
    expected: set[str],
    allowed: set[str] | frozenset[str],
    service: str,
    field: str,
) -> None:
    unexpected = sorted(set(values) - set(allowed))
    if unexpected:
        hint = (
            "; declare carry or drop with --env-deviations "
            "(fast lane: AIW_FAST_LANE_ENV_DEVIATIONS)"
            if field == "environment" else ""
        )
        raise AwsServiceReleaseEnvError(
            f"{service} {field} contains unexpected {unexpected[0]}{hint}"
        )
    missing = sorted(expected - set(values))
    if missing:
        raise AwsServiceReleaseEnvError(
            f"{service} {field} is missing required {missing[0]}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Derive nonsecret service task renderer inputs from current ECS task definitions."
        )
    )
    parser.add_argument("--api-task-definition", type=Path, required=True)
    parser.add_argument("--worker-task-definition", type=Path, required=True)
    parser.add_argument("--app-task-definition", type=Path, required=True)
    parser.add_argument("--aws-account-id", required=True)
    parser.add_argument("--aws-region", required=True)
    parser.add_argument("--api-image", required=True)
    parser.add_argument("--app-image", required=True)
    parser.add_argument("--git-sha", required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--release-tag", default="")
    parser.add_argument("--ses-identity-arn", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-deviations", type=Path, help="JSON list of approved service/name/action deviations")
    parser.add_argument("--env-deviations-report", type=Path, help="Write service/action/name audit rows as TSV")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        values = derive_service_release_env(
            api_task_definition=args.api_task_definition,
            worker_task_definition=args.worker_task_definition,
            app_task_definition=args.app_task_definition,
            aws_account_id=args.aws_account_id,
            aws_region=args.aws_region,
            api_image=args.api_image,
            app_image=args.app_image,
            git_sha=args.git_sha,
            build_id=args.build_id,
            release_tag=args.release_tag,
            ses_identity_arn=args.ses_identity_arn,
            env_deviations=args.env_deviations,
        )
        write_env_file(args.output, values)
        if args.env_deviations_report is not None:
            args.env_deviations_report.write_text("".join(
                f"env-deviation\t{entry['service']}\t{entry['action']}\t{entry['name']}\n"
                for entry in json.loads(values.get("AIW_SERVICE_ENV_DEVIATIONS", "[]"))
            ), encoding="utf-8")
    except AwsServiceReleaseEnvError as exc:
        print(f"aws-service-release-env: FAIL\n{exc}", file=sys.stderr)
        return 1
    print(f"aws-service-release-env: OK variables={len(values)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
