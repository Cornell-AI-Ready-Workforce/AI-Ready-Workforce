#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
# deploy-staging runs this file with a bare python; scripts.* needs apps/api.
if str(ROOT_DIR / "apps" / "api") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "apps" / "api"))

from scripts.aws_deploy_env_file import (
    WAIT_FILM_ALIASES,
    AwsTemplateRenderError as AwsTemplateRenderError,
    load_env_file as load_env_file,
    placeholder_value,
    read_render_env_deviations,
    validate_sign_on,
    validate_wait_film_aliases,
)
from scripts.aws_deploy_url_checks import owner_url_error, validate_domain, validate_https_url

AWS_DEPLOY_DIR = ROOT_DIR / "deploy" / "aws"
VARIABLE_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")
APP_TASK_DEFINITION = Path("ecs/task-definitions/app.json")
DEPLOY_IMAGE_VARIABLES = frozenset({"AIW_API_IMAGE", "AIW_APP_IMAGE"})
AWS_MODEL_PROVIDERS = frozenset({"litellm", "smoke"})
MODEL_PROVIDER_TASKS = frozenset(
    {
        Path("ecs/task-definitions/api.json"),
        Path("ecs/task-definitions/worker.json"),
    }
)
SERVICE_TASK_DEFINITIONS = (
    Path("ecs/task-definitions/api.json"),
    APP_TASK_DEFINITION,
    Path("ecs/task-definitions/worker.json"),
)
AWS_ACCOUNT_ID_PATTERN = re.compile(r"^\d{12}$")
AWS_REGION_PATTERN = re.compile(r"^[a-z]{2}-[a-z]+-\d$")
AWS_ARN_PATTERN = re.compile(
    r"^arn:(?P<partition>aws[a-zA-Z-]*):(?P<service>[^:]+):(?P<region>[^:]*):(?P<account>\d{12})?:(?P<resource>.+)$"
)
AWS_SUBNET_ID_PATTERN = re.compile(r"^subnet-[0-9a-fA-F]{8,}$")
AWS_SECURITY_GROUP_ID_PATTERN = re.compile(r"^sg-[0-9a-fA-F]{8,}$")
AWS_S3_BUCKET_PATTERN = re.compile(r"^(?!\d+\.\d+\.\d+\.\d+$)[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
AWS_ROUTE53_HOSTED_ZONE_ID_PATTERN = re.compile(r"^(?:/hostedzone/)?Z[A-Z0-9]{4,}$")
SES_IDENTITY_DOMAIN_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$",
    re.IGNORECASE,
)
SES_FROM_EMAIL_PATTERN = re.compile(
    rf"^[^@\s]+@(?P<domain>{SES_IDENTITY_DOMAIN_PATTERN.pattern[1:-1]})$",
    re.IGNORECASE,
)
TASK_DEFINITION_FAMILY_BY_KEY: dict[str, str] = {
    "AIW_MIGRATIONS_TASK_DEFINITION_ARN": "aiw-dedicated-migrations",
    "AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN": "aiw-dedicated-runtime-role-provision",
    "AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN": "aiw-dedicated-runtime-role-check",
    "AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN": "aiw-dedicated-migration-head-check",
    "AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_DEFINITION_ARN": "aiw-dedicated-bootstrap",
    "AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_DEFINITION_ARN": "aiw-dedicated-synthetic-staff-bootstrap",
    "AIW_API_TASK_DEFINITION_ARN": "aiw-dedicated-api",
    "AIW_WORKER_TASK_DEFINITION_ARN": "aiw-dedicated-worker",
    "AIW_APP_TASK_DEFINITION_ARN": "aiw-dedicated-app",
    "AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN": "aiw-dedicated-audit-verify",
    "AIW_ANALYTICS_DELIVERY_TASK_DEFINITION_ARN": "aiw-dedicated-analytics-delivery",
}
FIRST_BOOT_TASK_DEFINITION_KEYS = frozenset(
    {
        "AIW_MIGRATIONS_TASK_DEFINITION_ARN",
        "AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN",
        "AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN",
        "AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN",
        "AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_DEFINITION_ARN",
        "AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_DEFINITION_ARN",
    }
)

ARN_SERVICE_BY_KEY: dict[str, str] = {
    "AIW_ACM_CERTIFICATE_ARN": "acm",
    "AIW_SES_IDENTITY_ARN": "ses",
    "AIW_ECR_KMS_KEY_ARN": "kms",
    "AIW_ECS_CLUSTER_ARN": "ecs",
    "AIW_ECS_EXECUTION_ROLE_ARN": "iam",
    "AIW_ECS_FIRST_BOOT_EXECUTION_ROLE_ARN": "iam",
    "AIW_ECS_SYNTHETIC_STAFF_EXECUTION_ROLE_ARN": "iam",
    "AIW_ECS_TASK_ROLE_ARN": "iam",
    "AIW_API_TASK_ROLE_ARN": "iam",
    "AIW_APP_TASK_ROLE_ARN": "iam",
    "AIW_ECS_FIRST_BOOT_TASK_ROLE_ARN": "iam",
    "AIW_ECS_SYNTHETIC_STAFF_TASK_ROLE_ARN": "iam",
    "AIW_PUBLIC_ALB_ARN": "elasticloadbalancing",
    "AIW_HTTPS_LISTENER_ARN": "elasticloadbalancing",
    "AIW_API_TARGET_GROUP_ARN": "elasticloadbalancing",
    "AIW_APP_TARGET_GROUP_ARN": "elasticloadbalancing",
    "AIW_API_TASK_DEFINITION_ARN": "ecs",
    "AIW_APP_TASK_DEFINITION_ARN": "ecs",
    "AIW_WORKER_TASK_DEFINITION_ARN": "ecs",
    "AIW_MIGRATIONS_TASK_DEFINITION_ARN": "ecs",
    "AIW_RUNTIME_ROLE_PROVISION_TASK_DEFINITION_ARN": "ecs",
    "AIW_RUNTIME_ROLE_CHECK_TASK_DEFINITION_ARN": "ecs",
    "AIW_MIGRATION_HEAD_CHECK_TASK_DEFINITION_ARN": "ecs",
    "AIW_SYNTHETIC_TENANT_BOOTSTRAP_TASK_DEFINITION_ARN": "ecs",
    "AIW_SYNTHETIC_STAFF_BOOTSTRAP_TASK_DEFINITION_ARN": "ecs",
    "AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN": "ecs",
    "AIW_ANALYTICS_DELIVERY_TASK_DEFINITION_ARN": "ecs",
    "AIW_EVENTBRIDGE_SCHEDULER_ROLE_ARN": "iam",
    "AIW_AUDIT_SCHEDULE_DLQ_ARN": "sqs",
    "AIW_ANALYTICS_SCHEDULE_DLQ_ARN": "sqs",
    "AIW_SCHEDULE_DLQ_KMS_KEY_ARN": "kms",
    "AIW_PILOT_ALERTS_TOPIC_ARN": "sns",
    "AIW_DATABASE_URL_SECRET_ARN": "secretsmanager",
    "AIW_DATABASE_MASTER_SECRET_ARN": "secretsmanager",
    "AIW_RUNTIME_PASSWORD_SECRET_ARN": "secretsmanager",
    "AIW_LITELLM_API_KEY_SECRET_ARN": "secretsmanager",
    "AIW_ASSESSMENT_TOKEN_SECRET_SECRET_ARN": "secretsmanager",
    "AIW_PLATFORM_OPERATOR_EMAILS_SECRET_ARN": "secretsmanager",
    "AIW_PLATFORM_OPERATOR_PASSWORD_SECRET_ARN": "secretsmanager",
    "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN_SECRET_ARN": "secretsmanager",
    "AIW_SESSION_BINDING_SECRET_SECRET_ARN": "secretsmanager",
    "AIW_JWT_SIGNING_KEYS_SECRET_ARN": "secretsmanager",
    "AIW_REDIS_URL_SECRET_ARN": "secretsmanager",
    "AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN": "secretsmanager",
    "AIW_TENANT_KMS_KEY_ARN": "kms",
    "AIW_RDS_INSTANCE_ARN": "rds",
}
ARN_RESOURCE_PREFIX_BY_KEY: dict[str, tuple[str, ...]] = {
    "AIW_ACM_CERTIFICATE_ARN": ("certificate/",),
    "AIW_SES_IDENTITY_ARN": ("identity/",),
    "AIW_PUBLIC_ALB_ARN": ("loadbalancer/app/",),
    "AIW_HTTPS_LISTENER_ARN": ("listener/app/",),
    "AIW_RDS_INSTANCE_ARN": ("db:", "cluster:"),
}
HTTPS_URL_KEYS = frozenset(
    {
        "AIW_LITELLM_BASE_URL",
        "AIW_ANALYTICS_DELIVERY_URL",
        "AIW_API_BASE_URL",
        "AIW_APP_BASE_URL",
        "NEXT_PUBLIC_AIW_APP_BASE_URL",
    }
)
DNS_RECORD_NAME_KEYS = frozenset({"AIW_APP_DNS_RECORD_NAME", "AIW_API_DNS_RECORD_NAME"})
SUBNET_ID_KEYS = frozenset({"AIW_PRIVATE_SUBNET_ID_1", "AIW_PRIVATE_SUBNET_ID_2"})
SECURITY_GROUP_ID_KEYS = frozenset(
    {
        "AIW_API_SECURITY_GROUP_ID",
        "AIW_APP_SECURITY_GROUP_ID",
        "AIW_WORKER_SECURITY_GROUP_ID",
    }
)


@dataclass(frozen=True)
class RenderedTemplate:
    source_path: Path
    relative_path: Path
    required_variables: tuple[str, ...]
    rendered_text: str


def render_templates(
    *,
    deploy_dir: Path = AWS_DEPLOY_DIR,
    env_file: Path,
    output_dir: Path | None = None,
    allow_placeholder_values: bool = False,
    task_definitions_only: bool = False,
    service_task_definitions_only: bool = False,
    service_components: tuple[str, ...] | None = None,
) -> list[RenderedTemplate]:
    if task_definitions_only and service_task_definitions_only:
        raise AwsTemplateRenderError("task definition render modes are mutually exclusive")
    if service_components and not service_task_definitions_only:
        raise AwsTemplateRenderError(
            "service components require --service-task-definitions-only"
        )
    file_values = load_env_file(env_file)
    env_values = {**os.environ, **file_values}
    deviations = read_render_env_deviations(file_values.get("AIW_SERVICE_ENV_DEVIATIONS", "[]"))
    if deviations and not service_task_definitions_only:
        raise AwsTemplateRenderError("env deviations require --service-task-definitions-only")
    email_provider = str(env_values.get("AIW_EMAIL_PROVIDER", "")).strip().lower()
    validate_sign_on(env_values)
    if email_provider != "ses":
        raise AwsTemplateRenderError("AIW_EMAIL_PROVIDER=ses is required for AWS staging")
    rendered: list[RenderedTemplate] = []
    failures: list[str] = []
    provider = str(env_values.get("AIW_MODEL_PROVIDER", "")).strip().lower()
    if not provider:
        raise AwsTemplateRenderError("AIW_MODEL_PROVIDER must be explicitly set")
    if provider not in AWS_MODEL_PROVIDERS:
        raise AwsTemplateRenderError("AIW_MODEL_PROVIDER must be one of: litellm, smoke")
    env_values["AIW_MODEL_PROVIDER"] = provider
    paths = _template_paths(
        deploy_dir,
        task_definitions_only=task_definitions_only,
        service_task_definitions_only=service_task_definitions_only,
        service_components=service_components,
    )
    aliases = env_values.get(WAIT_FILM_ALIASES, "").strip()
    include_wait_films = bool(aliases)
    if include_wait_films and deploy_dir / APP_TASK_DEFINITION in paths:
        validate_wait_film_aliases(aliases)
    required_env_names = _required_template_variables(paths, deploy_dir, provider, include_wait_films)
    # Plain task environment: stop before any template is written.
    if "AIW_DATABASE_OWNER_URL" in required_env_names and (
        owner_error := owner_url_error(str(env_values.get("AIW_DATABASE_OWNER_URL", "")))
    ):
        raise AwsTemplateRenderError(owner_error)
    if service_task_definitions_only:
        required_env_names.update(
            {"AIW_AWS_ACCOUNT_ID", "AIW_SES_IDENTITY_ARN"}
        )
    else:
        required_env_names.add("AIW_SES_IDENTITY_ARN")
        if (
            task_definitions_only
            and not allow_placeholder_values
            and not str(env_values.get("AIW_SES_IDENTITY_ARN", "")).strip()
        ):
            failures.append("deploy preflight: missing AIW_SES_IDENTITY_ARN")
    if not task_definitions_only and not service_task_definitions_only:
        required_env_names.update(FIRST_BOOT_TASK_DEFINITION_KEYS)
        for name in sorted(FIRST_BOOT_TASK_DEFINITION_KEYS):
            if not str(env_values.get(name, "")).strip():
                failures.append(f"deploy preflight: missing {name}")
    if not allow_placeholder_values:
        failures.extend(_validate_private_deploy_env(env_values, required_env_names))
    for path in paths:
        relative = path.relative_to(deploy_dir)
        raw = _task_render_source(
            relative,
            path.read_text(encoding="utf-8"),
            provider,
            include_wait_films,
        )
        if relative in SERVICE_TASK_DEFINITIONS:
            document = json.loads(raw)
            collector = next(item for item in document["containerDefinitions"] if item["name"] == "otel-collector")
            collector["environment"].append({
                "name": "AOT_CONFIG_CONTENT",
                "value": (deploy_dir / "otel/collector.yaml").read_text(encoding="utf-8"),
            })
            raw = json.dumps(document, indent=2) + "\n"
        required_variables = tuple(sorted(set(VARIABLE_PATTERN.findall(raw))))
        for name in required_variables:
            value = env_values.get(name, "")
            if name == "AIW_RELEASE_TAG" and value == "":
                continue
            if not str(value).strip():
                failures.append(f"{relative}: missing {name}")
            elif (
                not allow_placeholder_values
                and name != WAIT_FILM_ALIASES
                and placeholder_value(str(value))
            ):
                failures.append(f"{relative}: placeholder value for {name}")
            elif name in DEPLOY_IMAGE_VARIABLES and not allow_placeholder_values:
                if image_reference_error := _image_reference_error(str(value)):
                    failures.append(f"{relative}: invalid image reference for {name}: {image_reference_error}")
        rendered_text = VARIABLE_PATTERN.sub(
            lambda match: json.dumps(
                str(env_values.get(match.group(1), "")),
                ensure_ascii=False,
            )[1:-1],
            raw,
        )
        if VARIABLE_PATTERN.search(rendered_text):
            failures.append(f"{relative}: unresolved template variable")
        try:
            document = json.loads(rendered_text)
        except json.JSONDecodeError as exc:
            failures.append(f"{relative}: rendered JSON invalid at line {exc.lineno} column {exc.colno}: {exc.msg}")
            continue
        if deviations and relative in SERVICE_TASK_DEFINITIONS:
            container = next(item for item in document["containerDefinitions"] if item["name"] == relative.stem)
            for entry in deviations:
                if entry["service"] != relative.stem:
                    continue
                if any(item["name"] == entry["name"] for item in container["environment"] + container["secrets"]):
                    raise AwsTemplateRenderError(f"{relative}: env deviation {entry['name']} conflicts with the template")
                if entry["action"] == "carry":
                    container["environment"].append({"name": entry["name"], "value": entry["value"]})
            rendered_text = json.dumps(document, indent=2) + "\n"
        rendered.append(
            RenderedTemplate(
                source_path=path,
                relative_path=relative,
                required_variables=required_variables,
                rendered_text=rendered_text,
            )
        )
        if output_dir is not None:
            destination = output_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(rendered_text, encoding="utf-8")
    if failures:
        raise AwsTemplateRenderError("\n".join(failures))
    return rendered


def _task_render_source(relative: Path, raw: str, provider: str, include_wait_films: bool) -> str:
    if relative == APP_TASK_DEFINITION and not include_wait_films:
        document = json.loads(raw)
        container = document["containerDefinitions"][0]
        container["environment"] = [
            item for item in container.get("environment", []) if item["name"] != WAIT_FILM_ALIASES
        ]
        return json.dumps(document, indent=2) + "\n"
    if provider != "smoke" or relative not in MODEL_PROVIDER_TASKS:
        return raw
    document = json.loads(raw)
    container = document["containerDefinitions"][0]
    container["environment"] = [
        item
        for item in container.get("environment", [])
        if item.get("name") != "AIW_LITELLM_BASE_URL"
    ]
    container["secrets"] = [
        item
        for item in container.get("secrets", [])
        if item.get("name") != "AIW_LITELLM_API_KEY"
    ]
    return json.dumps(document, indent=2) + "\n"


def _template_paths(
    deploy_dir: Path,
    *,
    task_definitions_only: bool,
    service_task_definitions_only: bool,
    service_components: tuple[str, ...] | None,
) -> list[Path]:
    if service_task_definitions_only:
        selected = set(service_components or ("api", "app", "worker"))
        return [
            deploy_dir / path
            for path in SERVICE_TASK_DEFINITIONS
            if path.stem in selected
        ]
    paths = sorted(deploy_dir.rglob("*.json"))
    if not task_definitions_only:
        return paths
    task_definitions_dir = deploy_dir / "ecs" / "task-definitions"
    return [path for path in paths if path.parent == task_definitions_dir]


def _required_template_variables(
    paths: list[Path],
    deploy_dir: Path,
    provider: str,
    include_wait_films: bool,
) -> set[str]:
    required: set[str] = set()
    for path in paths:
        raw = _task_render_source(
            path.relative_to(deploy_dir),
            path.read_text(encoding="utf-8"),
            provider,
            include_wait_films,
        )
        required.update(VARIABLE_PATTERN.findall(raw))
    return required


def _image_reference_error(value: str) -> str | None:
    image = value.strip()
    image_without_digest = image.split("@", 1)[0]
    last_segment = image_without_digest.rsplit("/", 1)[-1]
    if ":" not in last_segment:
        return "missing immutable tag"
    tag = last_segment.rsplit(":", 1)[1].strip().lower()
    if not tag:
        return "missing immutable tag"
    if tag == "latest":
        return "mutable latest tag"
    return None


def _validate_private_deploy_env(env_values: dict[str, str], required_env_names: set[str]) -> list[str]:
    failures: list[str] = []
    account_id = str(env_values.get("AIW_AWS_ACCOUNT_ID", "")).strip()
    region = str(env_values.get("AIW_AWS_REGION", "")).strip()

    if "AIW_AWS_ACCOUNT_ID" in required_env_names and not AWS_ACCOUNT_ID_PATTERN.fullmatch(account_id):
        failures.append("AIW_AWS_ACCOUNT_ID must be a 12-digit AWS account id")
    if "AIW_AWS_REGION" in required_env_names and not AWS_REGION_PATTERN.fullmatch(region):
        failures.append("AIW_AWS_REGION must look like an AWS region, for example us-east-1")

    for key in sorted(required_env_names):
        value = str(env_values.get(key, "")).strip()
        if not value:
            continue
        if key in ARN_SERVICE_BY_KEY:
            failures.extend(
                _validate_arn(
                    key,
                    value,
                    expected_service=ARN_SERVICE_BY_KEY[key],
                    region=region,
                    account_id=account_id,
                    resource_prefixes=ARN_RESOURCE_PREFIX_BY_KEY.get(key),
                )
            )
            if key in TASK_DEFINITION_FAMILY_BY_KEY:
                family = TASK_DEFINITION_FAMILY_BY_KEY[key]
                expected = rf"task-definition/{re.escape(family)}:[0-9]+"
                match = AWS_ARN_PATTERN.fullmatch(value)
                if (
                    match is not None
                    and re.fullmatch(expected, match.group("resource")) is None
                ):
                    failures.append(
                        f"{key} must name exact {family} revision ARN"
                    )
        elif key in SUBNET_ID_KEYS and not AWS_SUBNET_ID_PATTERN.fullmatch(value):
            failures.append(f"{key} must look like an AWS subnet id")
        elif key in SECURITY_GROUP_ID_KEYS and not AWS_SECURITY_GROUP_ID_PATTERN.fullmatch(value):
            failures.append(f"{key} must look like an AWS security group id")
        elif key in HTTPS_URL_KEYS:
            failures.extend(validate_https_url(key, value))
        elif key == "AIW_APP_BASE_DOMAIN" or key in DNS_RECORD_NAME_KEYS:
            failures.extend(validate_domain(key, value))
        elif key == "AIW_ROUTE53_HOSTED_ZONE_ID" and not AWS_ROUTE53_HOSTED_ZONE_ID_PATTERN.fullmatch(value):
            failures.append("AIW_ROUTE53_HOSTED_ZONE_ID must look like a Route 53 hosted zone id")
        elif key == "AIW_OBJECT_STORAGE_BUCKET" and not AWS_S3_BUCKET_PATTERN.fullmatch(value):
            failures.append("AIW_OBJECT_STORAGE_BUCKET must be a valid S3 bucket name")
        elif key == "AIW_BUILD_ID" and placeholder_value(value):
            failures.append("AIW_BUILD_ID must be a real release/build identifier")
        elif key == "AIW_GIT_SHA" and placeholder_value(value):
            failures.append("AIW_GIT_SHA must be a real immutable git sha")
    if {
        "AIW_SES_IDENTITY_ARN",
        "AIW_EMAIL_FROM",
    }.issubset(required_env_names):
        failures.extend(_validate_ses_sender_identity(env_values))
    return failures


def _validate_ses_sender_identity(env_values: dict[str, str]) -> list[str]:
    identity_arn = str(env_values.get("AIW_SES_IDENTITY_ARN", "")).strip()
    sender = str(env_values.get("AIW_EMAIL_FROM", "")).strip()
    arn_match = AWS_ARN_PATTERN.fullmatch(identity_arn)
    identity_domain = ""
    if arn_match is not None:
        resource = arn_match.group("resource")
        if resource.startswith("identity/"):
            identity_domain = resource.removeprefix("identity/")
    if not SES_IDENTITY_DOMAIN_PATTERN.fullmatch(identity_domain):
        return ["AIW_SES_IDENTITY_ARN must name an exact domain identity"]
    sender_match = SES_FROM_EMAIL_PATTERN.fullmatch(sender)
    if sender_match is None:
        return ["AIW_EMAIL_FROM must be a plain sender email address"]
    if sender_match.group("domain").casefold() != identity_domain.casefold():
        return [
            "AIW_EMAIL_FROM domain must match "
            "AIW_SES_IDENTITY_ARN domain"
        ]
    return []


def _validate_arn(
    key: str,
    value: str,
    *,
    expected_service: str,
    region: str,
    account_id: str,
    resource_prefixes: tuple[str, ...] | None = None,
) -> list[str]:
    match = AWS_ARN_PATTERN.fullmatch(value)
    if match is None:
        return [f"{key} must be a valid AWS ARN"]
    failures: list[str] = []
    service = match.group("service")
    arn_region = match.group("region")
    arn_account = match.group("account") or ""
    resource = match.group("resource")
    if service != expected_service:
        article = "an" if expected_service[:1].lower() in {"a", "e", "i", "o", "u"} else "a"
        failures.append(f"{key} must be {article} {expected_service} ARN")
    if service != "iam" and region and arn_region != region:
        failures.append(f"{key} region {arn_region or '<empty>'} must match AIW_AWS_REGION {region}")
    if account_id and arn_account != account_id:
        failures.append(f"{key} account {arn_account or '<empty>'} must match AIW_AWS_ACCOUNT_ID {account_id}")
    if resource_prefixes and not resource.startswith(resource_prefixes):
        expected = " or ".join(resource_prefixes)
        failures.append(f"{key} resource must start with {expected}")
    return failures


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render and validate deploy/aws JSON templates.")
    parser.add_argument("--deploy-dir", type=Path, default=AWS_DEPLOY_DIR)
    parser.add_argument("--env-file", type=Path, default=AWS_DEPLOY_DIR / ".env")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--allow-placeholder-values",
        action="store_true",
        help="Allow example placeholder values. Use only for repo contract checks, not real deploy preflight.",
    )
    render_mode = parser.add_mutually_exclusive_group()
    render_mode.add_argument(
        "--task-definitions-only",
        action="store_true",
        help="Render only ECS task definitions before their first registration.",
    )
    render_mode.add_argument(
        "--service-task-definitions-only",
        action="store_true",
        help="Render only the API, worker, and app service task definitions.",
    )
    parser.add_argument(
        "--service-component",
        action="append",
        choices=("api", "worker", "app"),
        dest="service_components",
        help="With --service-task-definitions-only, render only this component.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        rendered = render_templates(
            deploy_dir=args.deploy_dir,
            env_file=args.env_file,
            output_dir=args.output_dir,
            allow_placeholder_values=args.allow_placeholder_values,
            task_definitions_only=args.task_definitions_only,
            service_task_definitions_only=args.service_task_definitions_only,
            service_components=(
                tuple(args.service_components)
                if args.service_components
                else None
            ),
        )
    except AwsTemplateRenderError as exc:
        print(f"aws-template-render: FAIL\n{exc}", file=sys.stderr)
        return 1
    print(f"aws-template-render: OK templates={len(rendered)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
