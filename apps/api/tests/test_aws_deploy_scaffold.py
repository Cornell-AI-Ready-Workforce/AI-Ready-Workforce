from __future__ import annotations

import json
import re
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from deploy_test_env import DEPLOY_VALUES, replace_env_value as _replace_env_value
from scripts.render_aws_deploy_templates import AwsTemplateRenderError, render_templates


ROOT = Path(__file__).resolve().parents[3]
AWS_DEPLOY = ROOT / "deploy/aws"
TASK_DEFINITIONS = AWS_DEPLOY / "ecs/task-definitions"
SERVICE_DEFINITIONS = AWS_DEPLOY / "ecs/service-definitions"
SCHEDULE_DEFINITIONS = AWS_DEPLOY / "eventbridge-scheduler"
IAM_DEFINITIONS = AWS_DEPLOY / "iam"
SQS_DEFINITIONS = AWS_DEPLOY / "sqs"
CLOUDWATCH_DEFINITIONS = AWS_DEPLOY / "cloudwatch"
TERRAFORM_ROOT = AWS_DEPLOY / "terraform"
TASK_SECRET_REFERENCE_FILTER = AWS_DEPLOY / "ecs/task-definition-secret-arns.jq"


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def _assert_hcl_assignment(text: str, key: str, value: str) -> None:
    assert re.search(
        rf"(?m)^\s*{re.escape(key)}\s*=\s*{re.escape(value)}\s*$",
        text,
    )


def _container(task_name: str) -> dict:
    task = _json(TASK_DEFINITIONS / f"{task_name}.json")
    assert task["networkMode"] == "awsvpc"
    assert "FARGATE" in task["requiresCompatibilities"]
    assert task["cpu"]
    assert task["memory"]
    assert task["executionRoleArn"].startswith("${")
    assert task["taskRoleArn"].startswith("${")
    return task["containerDefinitions"][0]


def _task(task_name: str) -> dict:
    return _json(TASK_DEFINITIONS / f"{task_name}.json")


def _env(container: dict) -> dict[str, str]:
    return {item["name"]: item["value"] for item in container.get("environment", [])}


def _secret_names(container: dict) -> set[str]:
    return {item["name"] for item in container.get("secrets", [])}


def _secret_sources(container: dict) -> dict[str, str]:
    return {item["name"]: item["valueFrom"] for item in container.get("secrets", [])}


def _strict_env_file(tmp_path: Path) -> Path:
    content = (AWS_DEPLOY / ".env.example").read_text()
    content = content.replace("123456789012", "210987654321")
    content = content.replace("replace-with-immutable-git-sha", "abc1234def56")
    content = content.replace("replace-with-release-build-id", "abc1234def56")
    content = content.replace("key/replace-me", "key/12345678-1234-1234-1234-123456789abc")
    content = content.replace(
        "key/replace-schedule-dlq-key",
        "key/87654321-4321-4321-4321-cba987654321",
    )
    content = content.replace(
        "key/replace-tenant-artifact-key",
        "key/11111111-2222-3333-4444-555555555555",
    )
    content = content.replace(
        "synthetic-staff-token-replace",
        "synthetic-staff-token-AbCdEf",
    )
    content = content.replace("subnet-replace-1", "subnet-0abc123def4567890")
    content = content.replace("subnet-replace-2", "subnet-0def456abc1237890")
    content = content.replace("sg-api-replace", "sg-0abc123def4567890")
    content = content.replace("sg-app-replace", "sg-0def456abc1237890")
    content = content.replace("sg-worker-replace", "sg-0123456789abcdef0")
    content = content.replace(
        "targetgroup/aiw-staging-api/replace",
        "targetgroup/aiw-staging-api/abcdef1234567890",
    )
    content = content.replace(
        "targetgroup/aiw-staging-app/replace",
        "targetgroup/aiw-staging-app/0123456789abcdef",
    )
    content = content.replace(
        "loadbalancer/app/aiw-staging/replace",
        "loadbalancer/app/aiw-staging/abcdef1234567890",
    )
    content = content.replace(
        "listener/app/aiw-staging/replace",
        "listener/app/aiw-staging/abcdef1234567890/0123456789abcdef",
    )
    content = content.replace(
        "certificate/replace-with-acm-certificate",
        "certificate/12345678-1234-1234-1234-123456789abc",
    )
    content = content.replace("AIW_ROUTE53_HOSTED_ZONE_ID=replace-hosted-zone-id", "AIW_ROUTE53_HOSTED_ZONE_ID=Z0123456789ABCDE")
    content = content.replace("AIW_APP_DNS_RECORD_NAME=aiw-demo.example.com", "AIW_APP_DNS_RECORD_NAME=aiw-demo.ai-ready-workforce.test")
    content = content.replace("AIW_API_DNS_RECORD_NAME=api.aiw-demo.example.com", "AIW_API_DNS_RECORD_NAME=api.aiw-demo.ai-ready-workforce.test")
    content = content.replace("db:replace-rds-instance", "db:aiw-dedicated-postgres")
    content = content.replace("https://litellm.example.com/v1", "https://litellm.ai-ready-workforce.test/v1")
    content = content.replace(
        "https://analytics.example.com/ingest",
        "https://analytics.ai-ready-workforce.test/ingest",
    )
    content = content.replace("https://api.aiw-demo.example.com", "https://api.aiw-demo.ai-ready-workforce.test")
    content = content.replace("https://aiw-demo.example.com", "https://aiw-demo.ai-ready-workforce.test")
    content = content.replace("aiw-demo.example.com", "aiw-demo.ai-ready-workforce.test")
    env_file = tmp_path / "aws.env"
    env_file.write_text(content)
    for key, value in DEPLOY_VALUES.items():
        _replace_env_value(env_file, key, value)
    return env_file


def _rendered_json(rendered, relative_path: str) -> dict:
    item = next(
        item
        for item in rendered
        if item.relative_path.as_posix() == relative_path
    )
    return json.loads(item.rendered_text)


def _remove_env_value(env_file: Path, key: str) -> None:
    lines = [
        line
        for line in env_file.read_text().splitlines()
        if not line.startswith(f"{key}=")
    ]
    env_file.write_text("\n".join(lines))


def test_gate_d_secret_reference_filter_includes_jwt_environment_arn(tmp_path):
    output_dir = tmp_path / "rendered"
    render_templates(
        deploy_dir=AWS_DEPLOY,
        env_file=AWS_DEPLOY / ".env.example",
        output_dir=output_dir,
        allow_placeholder_values=True,
        task_definitions_only=True,
    )

    result = subprocess.run(
        [
            "jq",
            "-r",
            "-f",
            str(TASK_SECRET_REFERENCE_FILTER),
            *map(str, sorted((output_dir / "ecs/task-definitions").glob("*.json"))),
        ],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    expected_jwt_arn = (
        "arn:aws:secretsmanager:us-east-1:123456789012:"
        "secret:aiw/staging/jwt-signing-keys"
    )
    assert expected_jwt_arn in set(result.stdout.splitlines())


def test_aws_task_definition_preflight_renders_only_registration_inputs(tmp_path):
    output_dir = tmp_path / "rendered"

    rendered = render_templates(
        deploy_dir=AWS_DEPLOY,
        env_file=AWS_DEPLOY / ".env.example",
        output_dir=output_dir,
        allow_placeholder_values=True,
        task_definitions_only=True,
    )

    assert {item.relative_path for item in rendered} == {
        path.relative_to(AWS_DEPLOY)
        for path in TASK_DEFINITIONS.glob("*.json")
    }
    assert len(rendered) == 11
    assert not (output_dir / "ecs/service-definitions/api-service.json").exists()


def test_aws_template_render_rejects_missing_model_provider(
    tmp_path,
    monkeypatch,
):
    env_file = _strict_env_file(tmp_path)
    _remove_env_value(env_file, "AIW_MODEL_PROVIDER")
    monkeypatch.delenv("AIW_MODEL_PROVIDER", raising=False)

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_MODEL_PROVIDER must be explicitly set",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_requires_valid_synthetic_staff_handoff_arn(
    tmp_path,
):
    env_file = _strict_env_file(tmp_path)
    _remove_env_value(env_file, "AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN")

    with pytest.raises(
        AwsTemplateRenderError,
        match="missing AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )

    _replace_env_value(
        env_file,
        "AIW_MODEL_PROVIDER",
        "litellm",
    )
    with env_file.open("a", encoding="utf-8") as handle:
        handle.write("\nAIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN=not-an-arn\n")

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN must be a valid AWS ARN",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


@pytest.mark.parametrize("provider", ["direct_openai"])
def test_aws_template_render_rejects_unsupported_model_provider(
    tmp_path,
    provider,
):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(env_file, "AIW_MODEL_PROVIDER", provider)

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_MODEL_PROVIDER must be one of: litellm, smoke",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


@pytest.mark.parametrize(
    "missing_key",
    ["AIW_LITELLM_BASE_URL", "AIW_LITELLM_API_KEY_SECRET_ARN"],
)
def test_aws_template_render_litellm_requires_runtime_inputs(
    tmp_path,
    missing_key,
    monkeypatch,
):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(env_file, "AIW_MODEL_PROVIDER", "litellm")
    _remove_env_value(env_file, missing_key)
    monkeypatch.delenv(missing_key, raising=False)

    with pytest.raises(AwsTemplateRenderError, match=rf"missing {missing_key}"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_litellm_preserves_runtime_wiring(tmp_path):
    env_file = _strict_env_file(tmp_path)
    rendered = render_templates(
        deploy_dir=AWS_DEPLOY,
        env_file=env_file,
        allow_placeholder_values=False,
    )
    by_path = {str(item.relative_path): item for item in rendered}
    for task_name in ("api", "worker"):
        item = by_path[f"ecs/task-definitions/{task_name}.json"]
        container = json.loads(item.rendered_text)["containerDefinitions"][0]
        assert _env(container)["AIW_MODEL_PROVIDER"] == "litellm"
        assert _env(container)["AIW_LITELLM_BASE_URL"] == (
            "https://litellm.ai-ready-workforce.test/v1"
        )
        assert _secret_sources(container)["AIW_LITELLM_API_KEY"] == (
            "arn:aws:secretsmanager:us-east-1:210987654321:"
            "secret:aiw/staging/litellm-api-key"
        )
        assert "AIW_MODEL_PROVIDER" in item.required_variables


def test_aws_template_render_rejects_placeholder_values_without_example_mode():
    with pytest.raises(AwsTemplateRenderError, match="placeholder value"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=AWS_DEPLOY / ".env.example",
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_missing_required_variable(tmp_path):
    env_file = _strict_env_file(tmp_path)
    lines = [
        line
        for line in env_file.read_text().splitlines()
        if not line.startswith("AIW_API_IMAGE=")
    ]
    env_file.write_text("\n".join(lines))

    with pytest.raises(AwsTemplateRenderError, match="missing AIW_API_IMAGE"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


@pytest.mark.parametrize("provider", ["", "resend"])
def test_aws_template_render_requires_ses(
    tmp_path,
    provider,
):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(env_file, "AIW_EMAIL_PROVIDER", provider)

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_EMAIL_PROVIDER=ses is required for AWS staging",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )

def test_ses_template_render_grants_only_exact_identity(tmp_path):
    env_file = _strict_env_file(tmp_path)

    rendered = render_templates(
        deploy_dir=AWS_DEPLOY,
        env_file=env_file,
        allow_placeholder_values=False,
    )

    policy = _rendered_json(
        rendered,
        "iam/ecs-task-role-permissions.json",
    )
    statements = {item["Sid"]: item for item in policy["Statement"]}
    send_email = statements["SendTransactionalEmailWithSes"]
    assert send_email["Action"] == "ses:SendEmail"
    assert send_email["Resource"] == (
        "arn:aws:ses:us-east-1:210987654321:"
        "identity/mail.aiw-demo.ai-ready-workforce.test"
    )


def test_aws_template_render_rejects_latest_image_tags(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_API_IMAGE",
        "210987654321.dkr.ecr.us-east-1.amazonaws.com/aiw-api:latest",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_API_IMAGE: mutable latest tag"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_malformed_secret_arns(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_DATABASE_URL_SECRET_ARN",
        "arn:aws:ssm:us-east-1:210987654321:parameter/aiw/database-url",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_DATABASE_URL_SECRET_ARN must be a secretsmanager ARN"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_full_deploy_preflight_rejects_family_only_one_shot_reference(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_MIGRATIONS_TASK_DEFINITION_ARN",
        (
            "arn:aws:ecs:us-east-1:210987654321:"
            "task-definition/aiw-dedicated-migrations"
        ),
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match=(
            "AIW_MIGRATIONS_TASK_DEFINITION_ARN must name exact "
            "aiw-dedicated-migrations revision ARN"
        ),
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_api_and_worker_inject_shared_redis_url_secret():
    # The per-IP rate limiter (audit #9) runs on Redis/ElastiCache so the window
    # is shared across the API tasks. AIW_REDIS_URL carries an AUTH token, so it
    # is injected as a managed secret. The worker also runs validate_runtime_env
    # at boot, and the production guard requires AIW_REDIS_URL, so both tasks
    # inject it.
    for task_name in ("api", "worker"):
        sources = _secret_sources(_container(task_name))
        assert sources.get("AIW_REDIS_URL") == "${AIW_REDIS_URL_SECRET_ARN}"


def test_terraform_ses_permissions_are_identity_scoped_without_resend_secrets():
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    staging = TERRAFORM_ROOT / "staging"
    bootstrap_variables = (bootstrap / "variables.tf").read_text()
    bootstrap_iam = (bootstrap / "iam.tf").read_text()
    bootstrap_example = (bootstrap / "terraform.tfvars.example").read_text()
    staging_variables = (staging / "variables.tf").read_text()
    staging_iam = (staging / "iam.tf").read_text()
    staging_secrets = (staging / "secrets.tf").read_text()
    staging_example = (staging / "terraform.tfvars.example").read_text()

    for variables, example in (
        (bootstrap_variables, bootstrap_example),
        (staging_variables, staging_example),
    ):
        assert 'variable "ses_identity_arn"' in variables
        assert "identity/" in variables
        assert "ses_identity_arn" in example

    for policy in (bootstrap_iam, staging_iam):
        statement = policy.split(
            'sid       = "SendTransactionalEmailWithSes"',
            maxsplit=1,
        )[1].split("\n  }", maxsplit=1)[0]
        assert 'actions   = ["ses:SendEmail"]' in statement
        assert "resources = [var.ses_identity_arn]" in statement
        assert "ses:SendRawEmail" not in statement
        assert 'resources = ["*"]' not in statement

    assert '"resend-api-key"' not in staging_secrets
    assert '"resend-webhook-secret"' not in staging_secrets


def test_api_injects_platform_operator_consent_and_retention_configuration():
    api = _container("api")
    secrets = _secret_sources(api)

    assert secrets["AIW_PLATFORM_OPERATOR_EMAILS"] == (
        "${AIW_PLATFORM_OPERATOR_EMAILS_SECRET_ARN}"
    )
    assert secrets["AIW_PLATFORM_OPERATOR_PASSWORD"] == (
        "${AIW_PLATFORM_OPERATOR_PASSWORD_SECRET_ARN}"
    )
    assert _env(api)["AIW_RAW_CONTENT_RETENTION_FLOOR"] == (
        "${AIW_RAW_CONTENT_RETENTION_FLOOR}"
    )
    assert "AIW_RAW_CONTENT_RETENTION_FLOOR" not in _env(_container("worker"))

    secret_contract = (TERRAFORM_ROOT / "staging/secrets.tf").read_text()
    for secret_name in (
        "platform-operator-emails",
        "platform-operator-password",
        "role-context-consent-text",
    ):
        assert f'"{secret_name}"' in secret_contract


def test_aws_template_render_rejects_malformed_ses_identity_arn(
    tmp_path,
):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_SES_IDENTITY_ARN",
        (
            "arn:aws:ses:us-east-1:210987654321:"
            "configuration-set/aiw-staging"
        ),
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match=(
            "AIW_SES_IDENTITY_ARN resource must start with identity/"
        ),
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_wildcard_ses_identity_arn(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_SES_IDENTITY_ARN",
        "arn:aws:ses:us-east-1:210987654321:identity/*",
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match="AIW_SES_IDENTITY_ARN must name an exact domain identity",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_sender_outside_ses_identity(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_EMAIL_FROM",
        "invites@other.ai-ready-workforce.test",
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match=(
            "AIW_EMAIL_FROM domain must match "
            "AIW_SES_IDENTITY_ARN domain"
        ),
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_task_definition_preflight_requires_ses_identity(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _remove_env_value(env_file, "AIW_SES_IDENTITY_ARN")

    with pytest.raises(
        AwsTemplateRenderError,
        match="deploy preflight: missing AIW_SES_IDENTITY_ARN",
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
            task_definitions_only=True,
        )


def test_aws_task_definition_preflight_rejects_sender_identity_mismatch(
    tmp_path,
):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_EMAIL_FROM",
        "invites@other.ai-ready-workforce.test",
    )

    with pytest.raises(
        AwsTemplateRenderError,
        match=(
            "AIW_EMAIL_FROM domain must match "
            "AIW_SES_IDENTITY_ARN domain"
        ),
    ):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
            task_definitions_only=True,
        )


def test_api_and_worker_disable_session_execution_with_writable_artifact_root():
    for task_name in ("api", "worker"):
        environment = _env(_container(task_name))

        assert environment.get("AIW_SESSION_EXECUTOR_BACKEND") == "disabled"
        assert environment.get("AIW_SESSION_ARTIFACTS_DIR") == "/tmp/session_artifacts"


def test_aws_template_render_rejects_malformed_redis_url_secret_arn(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_REDIS_URL_SECRET_ARN",
        "arn:aws:ssm:us-east-1:210987654321:parameter/aiw/redis-url",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_REDIS_URL_SECRET_ARN must be a secretsmanager ARN"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_arn_account_mismatch(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_ECS_CLUSTER_ARN",
        "arn:aws:ecs:us-east-1:999999999999:cluster/aiw-dedicated",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_ECS_CLUSTER_ARN account .* must match"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_invalid_network_ids(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(env_file, "AIW_PRIVATE_SUBNET_ID_1", "subnet-demo")

    with pytest.raises(AwsTemplateRenderError, match="AIW_PRIVATE_SUBNET_ID_1 must look like an AWS subnet id"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_invalid_route53_hosted_zone_id(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(env_file, "AIW_ROUTE53_HOSTED_ZONE_ID", "hosted-zone-demo")

    with pytest.raises(AwsTemplateRenderError, match="AIW_ROUTE53_HOSTED_ZONE_ID must look like a Route 53 hosted zone id"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_wrong_acm_certificate_service(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_ACM_CERTIFICATE_ARN",
        "arn:aws:iam::210987654321:server-certificate/aiw-demo",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_ACM_CERTIFICATE_ARN must be an acm ARN"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_aws_template_render_rejects_untagged_image_refs(tmp_path):
    env_file = _strict_env_file(tmp_path)
    _replace_env_value(
        env_file,
        "AIW_APP_IMAGE",
        "210987654321.dkr.ecr.us-east-1.amazonaws.com/aiw-app",
    )

    with pytest.raises(AwsTemplateRenderError, match="AIW_APP_IMAGE: missing immutable tag"):
        render_templates(
            deploy_dir=AWS_DEPLOY,
            env_file=env_file,
            allow_placeholder_values=False,
        )


def test_ecr_repositories_are_immutable_and_scanned():
    contract = _json(AWS_DEPLOY / "ecr-repositories.json")
    repositories = {repo["repositoryName"]: repo for repo in contract["repositories"]}

    assert {"aiw-api", "aiw-app"} == set(repositories)
    for repository in repositories.values():
        assert repository["imageTagMutability"] == "IMMUTABLE"
        assert repository["imageScanningConfiguration"] == {"scanOnPush": True}
        assert repository["encryptionConfiguration"]["encryptionType"] == "KMS"


def test_api_worker_and_app_tasks_are_production_fargate_tasks():
    api = _container("api")
    worker = _container("worker")
    app = _container("app")

    assert api["image"] == "${AIW_API_IMAGE}"
    assert worker["image"] == "${AIW_API_IMAGE}"
    assert app["image"] == "${AIW_APP_IMAGE}"
    assert ":latest" not in api["image"]
    assert ":latest" not in worker["image"]
    assert ":latest" not in app["image"]
    assert _task("api")["taskRoleArn"] == "${AIW_ECS_TASK_ROLE_ARN}"
    assert _task("worker")["taskRoleArn"] == "${AIW_ECS_TASK_ROLE_ARN}"
    assert _task("app")["taskRoleArn"] == "${AIW_APP_TASK_ROLE_ARN}"

    for container in (api, worker):
        env = _env(container)
        assert env["AIW_RUNTIME_ENV"] == "production"
        assert env["AIW_DEPLOY_TIER"] == "dedicated"
        assert env["AIW_DEV_PORTAL_ENABLED"] == "false"
        assert env["AIW_BOOTSTRAP_AUTH_ENABLED"] == "false"
        if container["name"] == "api":
            assert env["AIW_TRUSTED_PROXY_HOPS"] == "1"
        assert env["AIW_MANAGED_SECRETS_ENABLED"] == "true"
        assert env["AIW_MANAGED_SECRETS_REQUIRED"] == "true"
        assert env["AIW_MODEL_PROVIDER"] == "${AIW_MODEL_PROVIDER}"
        assert env["AIW_SYNTHETIC_STAGING"] == "${AIW_SYNTHETIC_STAGING}"
        assert env["AIW_JWT_SIGNING_KEYS_SECRET_ID"] == "${AIW_JWT_SIGNING_KEYS_SECRET_ARN}"
        assert env["AIW_OBJECT_STORAGE_BACKEND"] == "s3"
        assert env["AIW_OBJECT_STORAGE_BUCKET"] == "${AIW_OBJECT_STORAGE_BUCKET}"
        assert env["AIW_OBJECT_STORAGE_REGION"] == "${AIW_AWS_REGION}"
        assert env["AIW_ANALYTICS_DELIVERY_MODE"] == "disabled"
        assert "AIW_ANALYTICS_DELIVERY_URL" not in env
        assert {
            "AIW_DATABASE_URL",
            "AIW_LITELLM_API_KEY",
            "AIW_ASSESSMENT_TOKEN_SECRET",
        } <= _secret_names(
            container
        )
        assert "AIW_ANALYTICS_DELIVERY_BEARER_TOKEN" not in _secret_names(container)
        assert "AIW_DATABASE_OWNER_URL" not in _secret_names(container)

    assert {
        "AIW_PLATFORM_OPERATOR_EMAILS",
        "AIW_PLATFORM_OPERATOR_PASSWORD",
    } <= _secret_names(api)
    assert not {
        "AIW_PLATFORM_OPERATOR_EMAILS",
        "AIW_PLATFORM_OPERATOR_PASSWORD",
    } & _secret_names(worker)

    assert _env(api)["AIW_DATABASE_APPLICATION_NAME"] == "aiw-api"
    assert _env(worker)["AIW_DATABASE_APPLICATION_NAME"] == "aiw-worker"

    app_env = _env(app)
    assert app_env["NODE_ENV"] == "production"
    assert app_env["AIW_API_BASE_URL"] == "${AIW_API_BASE_URL}"
    assert app_env["AIW_APP_BASE_DOMAIN"] == "${AIW_APP_BASE_DOMAIN}"
    assert app_env["AIW_BUILD_ID"] == "${AIW_BUILD_ID}"
    assert app_env["AIW_GIT_SHA"] == "${AIW_GIT_SHA}"
    assert {"AIW_SESSION_BINDING_SECRET"} <= _secret_names(app)


def test_ecs_task_containers_are_hardened_for_production():
    for task_name in (
        "analytics-delivery",
        "api",
        "app",
        "audit-verify",
        "bootstrap",
        "migration-head-check",
        "migrations",
        "runtime-role-check",
        "runtime-role-provision",
        "synthetic-staff-bootstrap",
        "worker",
    ):
        task = _task(task_name)
        container = task["containerDefinitions"][0]

        assert task["volumes"] == [{"name": "tmp"}]
        expected_user = "65532" if task_name == "app" else "1001"
        assert container["user"] == expected_user
        assert container["readonlyRootFilesystem"] is True
        assert container["mountPoints"] == [
            {"sourceVolume": "tmp", "containerPath": "/tmp", "readOnly": False}
        ]
        assert container["linuxParameters"]["capabilities"] == {"drop": ["ALL"]}


def test_api_and_app_containers_have_http_readiness_checks():
    api = _container("api")
    app = _container("app")

    # Readiness, not liveness: a task that booted but cannot reach RDS or read
    # its signing key must fail this check so the circuit breaker catches it.
    assert "/v1/meta/ready" in " ".join(api["healthCheck"]["command"])
    assert api["healthCheck"]["retries"] >= 3

    # The explicit HOSTNAME binding makes loopback and ALB HTTP probes reach the
    # same standalone server without weakening the route's readiness semantics.
    app_health_command = " ".join(app["healthCheck"]["command"])
    assert "fetch(" in app_health_command
    assert "http://127.0.0.1:3000/health" in app_health_command
    assert "r.ok" in app_health_command
    assert "node:net" not in app_health_command
    assert app["command"] == ["server.js"]
    assert app["healthCheck"]["command"][:2] == ["CMD", "/nodejs/bin/node"]
    assert app["healthCheck"]["retries"] >= 3


def test_app_task_binds_standalone_server_to_all_interfaces():
    app = _container("app")
    environment = {entry["name"]: entry["value"] for entry in app["environment"]}

    assert environment["HOSTNAME"] == "0.0.0.0"


def test_worker_container_has_liveness_health_check():
    # Audit #17 — without a health check ECS cannot detect a wedged lease loop.
    # The self-check exits non-zero once the worker's heartbeat file goes stale.
    worker = _container("worker")
    command = " ".join(worker["healthCheck"]["command"])
    assert "app.workers.heartbeat" in command
    assert worker["healthCheck"]["retries"] >= 3


def test_worker_owns_writable_tmp_without_an_init_container():
    # The API image declares VOLUME /tmp owned by the app user, so ECS copies
    # that ownership onto the bind mount. A root init container that chmods
    # /tmp fails once the directory belongs to another user (all capabilities
    # dropped, no CAP_FOWNER) and blocked the 2026-09-07 worker roll.
    task = _task("worker")
    worker = task["containerDefinitions"][0]

    assert [container["name"] for container in task["containerDefinitions"]] == ["worker", "otel-collector"]
    assert task["volumes"] == [{"name": "tmp"}]
    assert worker["user"] == "1001"
    assert worker["readonlyRootFilesystem"] is True
    assert worker["mountPoints"] == [
        {"sourceVolume": "tmp", "containerPath": "/tmp", "readOnly": False}
    ]


def test_one_shot_first_boot_and_bootstrap_tasks_are_explicit():
    migrations = _container("migrations")
    runtime_role_provision = _container("runtime-role-provision")
    runtime_role_check = _container("runtime-role-check")
    migration_head_check = _container("migration-head-check")
    bootstrap = _container("bootstrap")

    assert "alembic" in " ".join(migrations["command"])
    assert "provision_postgres_diagnostics.py" in " ".join(migrations["command"])
    assert _secret_names(migrations) == {"AIW_DATABASE_OWNER_PASSWORD"}
    assert _env(migrations)["AIW_DATABASE_URL"] == (
        "${AIW_DATABASE_OWNER_URL}"
    )
    assert _task("migrations")["executionRoleArn"] == (
        "${AIW_ECS_FIRST_BOOT_EXECUTION_ROLE_ARN}"
    )
    assert "provision_runtime_role.py" in " ".join(runtime_role_provision["command"])
    assert _secret_names(runtime_role_provision) == {
        "AIW_DATABASE_OWNER_PASSWORD",
        "AIW_RUNTIME_PASSWORD",
    }
    assert _task("runtime-role-provision")["executionRoleArn"] == (
        "${AIW_ECS_FIRST_BOOT_EXECUTION_ROLE_ARN}"
    )
    assert "check_runtime_role.py" in " ".join(runtime_role_check["command"])
    assert "--runtime-only" in runtime_role_check["command"]
    assert _secret_names(runtime_role_check) == {"AIW_DATABASE_URL"}
    assert "check_migration_head.py" in " ".join(migration_head_check["command"])
    assert _secret_names(migration_head_check) == {"AIW_DATABASE_URL"}
    assert "bootstrap_dedicated_tenant.py" in " ".join(bootstrap["command"])
    assert _env(bootstrap)["AIW_DEPLOY_TIER"] == "dedicated"
    assert {"AIW_DATABASE_URL"} <= _secret_names(bootstrap)
    for task_name in (
        "bootstrap",
        "migration-head-check",
        "migrations",
        "runtime-role-check",
        "runtime-role-provision",
    ):
        assert _task(task_name)["taskRoleArn"] == (
            "${AIW_ECS_FIRST_BOOT_TASK_ROLE_ARN}"
        )


def test_synthetic_staff_bootstrap_task_is_guarded_and_secret_only():
    task = _task("synthetic-staff-bootstrap")
    container = _container("synthetic-staff-bootstrap")
    env = _env(container)
    secret_sources = _secret_sources(container)

    assert task["family"] == "aiw-dedicated-synthetic-staff-bootstrap"
    assert task["executionRoleArn"] == (
        "${AIW_ECS_SYNTHETIC_STAFF_EXECUTION_ROLE_ARN}"
    )
    assert task["taskRoleArn"] == "${AIW_ECS_SYNTHETIC_STAFF_TASK_ROLE_ARN}"
    assert "bootstrap_synthetic_staff.py" in " ".join(container["command"])
    assert env["AIW_RUNTIME_ENV"] == "production"
    assert env["AIW_DEPLOY_TIER"] == "dedicated"
    assert env["AIW_SYNTHETIC_STAGING"] == "${AIW_SYNTHETIC_STAGING}"
    assert env["AIW_BOOTSTRAP_AUTH_ENABLED"] == "false"
    assert env["AIW_DEDICATED_TENANT_ID"] == "${AIW_DEDICATED_TENANT_ID}"
    assert env["AIW_DEDICATED_TENANT_SLUG"] == "${AIW_DEDICATED_TENANT_SLUG}"
    assert env["AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN"] == (
        "${AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN}"
    )
    assert secret_sources == {
        "AIW_DATABASE_URL": "${AIW_DATABASE_URL_SECRET_ARN}",
    }
    serialized = json.dumps(task)
    assert "AIW_DATABASE_OWNER_URL" not in serialized
    assert "AIW_AUTH_BOOTSTRAP_TOKEN" not in serialized
    assert "AIW_BOOTSTRAP_TOKEN" not in serialized


def test_service_definitions_enable_rollback_circuit_breaker():
    for service_name in ("api-service", "app-service", "worker-service"):
        service = _json(SERVICE_DEFINITIONS / f"{service_name}.json")
        deployment = service["deploymentConfiguration"]
        assert service["launchType"] == "FARGATE"
        assert service["networkConfiguration"]["awsvpcConfiguration"]["assignPublicIp"] == "DISABLED"
        assert deployment["deploymentCircuitBreaker"] == {"enable": True, "rollback": True}
        assert deployment["minimumHealthyPercent"] >= 50


def test_eventbridge_schedule_runs_audit_verify_task_with_retry_and_dlq():
    schedule = _json(SCHEDULE_DEFINITIONS / "audit-chain-nightly.json")
    target = schedule["Target"]
    ecs = target["EcsParameters"]

    assert schedule["ScheduleExpression"].startswith("cron(")
    assert schedule["FlexibleTimeWindow"] == {"Mode": "OFF"}
    assert target["Arn"] == "${AIW_ECS_CLUSTER_ARN}"
    assert target["RoleArn"] == "${AIW_EVENTBRIDGE_SCHEDULER_ROLE_ARN}"
    assert target["RetryPolicy"]["MaximumRetryAttempts"] >= 2
    assert target["DeadLetterConfig"]["Arn"] == "${AIW_AUDIT_SCHEDULE_DLQ_ARN}"
    assert ecs["TaskDefinitionArn"] == "${AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN}"
    assert ecs["LaunchType"] == "FARGATE"
    assert ecs["NetworkConfiguration"]["awsvpcConfiguration"]["AssignPublicIp"] == "DISABLED"


def test_eventbridge_schedule_runs_analytics_delivery_with_retry_and_dlq():
    schedule = _json(SCHEDULE_DEFINITIONS / "analytics-delivery-hourly.json")
    target = schedule["Target"]
    ecs = target["EcsParameters"]

    assert schedule["ScheduleExpression"].startswith("rate(")
    assert schedule["FlexibleTimeWindow"] == {"Mode": "OFF"}
    assert target["Arn"] == "${AIW_ECS_CLUSTER_ARN}"
    assert target["RoleArn"] == "${AIW_EVENTBRIDGE_SCHEDULER_ROLE_ARN}"
    assert target["RetryPolicy"]["MaximumRetryAttempts"] >= 2
    assert target["DeadLetterConfig"]["Arn"] == "${AIW_ANALYTICS_SCHEDULE_DLQ_ARN}"
    assert ecs["TaskDefinitionArn"] == "${AIW_ANALYTICS_DELIVERY_TASK_DEFINITION_ARN}"
    assert ecs["LaunchType"] == "FARGATE"
    assert ecs["NetworkConfiguration"]["awsvpcConfiguration"]["AssignPublicIp"] == "DISABLED"


def test_eventbridge_scheduler_role_is_scoped_to_scheduled_tasks_and_dlqs():
    trust = _json(IAM_DEFINITIONS / "eventbridge-scheduler-trust-policy.json")
    policy = _json(IAM_DEFINITIONS / "eventbridge-scheduler-permissions.json")

    trust_statement = trust["Statement"][0]
    assert trust_statement["Principal"] == {"Service": "scheduler.amazonaws.com"}
    assert trust_statement["Action"] == "sts:AssumeRole"
    assert trust_statement["Condition"]["StringEquals"]["aws:SourceAccount"] == "${AIW_AWS_ACCOUNT_ID}"
    assert trust_statement["Condition"]["ArnEquals"]["aws:SourceArn"] == (
        "arn:aws:scheduler:${AIW_AWS_REGION}:${AIW_AWS_ACCOUNT_ID}:"
        "schedule-group/default"
    )

    statements = {item["Sid"]: item for item in policy["Statement"]}
    assert statements["RunScheduledEcsTasks"]["Action"] == "ecs:RunTask"
    assert set(statements["RunScheduledEcsTasks"]["Resource"]) == {
        "${AIW_AUDIT_VERIFY_TASK_DEFINITION_ARN}",
        "${AIW_ANALYTICS_DELIVERY_TASK_DEFINITION_ARN}",
    }
    assert statements["PassEcsTaskRoles"]["Action"] == "iam:PassRole"
    assert set(statements["PassEcsTaskRoles"]["Resource"]) == {
        "${AIW_ECS_EXECUTION_ROLE_ARN}",
        "${AIW_ECS_TASK_ROLE_ARN}",
    }
    assert statements["PassEcsTaskRoles"]["Condition"]["StringLike"]["iam:PassedToService"] == "ecs-tasks.amazonaws.com"
    assert statements["SendScheduleFailuresToDlqs"]["Action"] == "sqs:SendMessage"
    assert set(statements["SendScheduleFailuresToDlqs"]["Resource"]) == {
        "${AIW_AUDIT_SCHEDULE_DLQ_ARN}",
        "${AIW_ANALYTICS_SCHEDULE_DLQ_ARN}",
    }


def test_ecs_task_role_policy_allows_runtime_secret_and_tenant_artifact_writes():
    policy = _json(IAM_DEFINITIONS / "ecs-task-role-permissions.json")
    statements = {item["Sid"]: item for item in policy["Statement"]}

    assert statements["ReadRuntimeManagedSecrets"]["Action"] == "secretsmanager:GetSecretValue"
    assert statements["ReadRuntimeManagedSecrets"]["Resource"] == "${AIW_JWT_SIGNING_KEYS_SECRET_ARN}"

    assert statements["WriteTenantExportArtifacts"]["Action"] == "s3:PutObject"
    assert statements["WriteTenantExportArtifacts"]["Resource"] == "arn:aws:s3:::${AIW_OBJECT_STORAGE_BUCKET}/*"

    assert set(statements["UseTenantExportKmsKey"]["Action"]) == {
        "kms:Decrypt",
        "kms:DescribeKey",
        "kms:Encrypt",
        "kms:GenerateDataKey",
    }
    assert statements["UseTenantExportKmsKey"]["Resource"] == "${AIW_TENANT_KMS_KEY_ARN}"
    assert statements["UseTenantExportKmsKey"]["Condition"]["StringEquals"] == {
        "kms:ViaService": "s3.${AIW_AWS_REGION}.amazonaws.com"
    }

    send_email = statements["SendTransactionalEmailWithSes"]
    assert send_email["Action"] == "ses:SendEmail"
    assert send_email["Resource"] == "${AIW_SES_IDENTITY_ARN}"


def test_schedule_dlq_queues_are_standard_encrypted_and_retained():
    contract = _json(SQS_DEFINITIONS / "schedule-dlqs.json")
    queues = {queue["QueueName"]: queue for queue in contract["queues"]}

    assert {"aiw-audit-schedule-dlq", "aiw-analytics-schedule-dlq"} == set(queues)
    for queue in queues.values():
        attrs = queue["Attributes"]
        assert attrs["MessageRetentionPeriod"] == "1209600"
        assert attrs["KmsMasterKeyId"] == "${AIW_SCHEDULE_DLQ_KMS_KEY_ARN}"
        assert attrs.get("FifoQueue") is None
        assert queue["Tags"]["service"] == "aiw"
        assert queue["Tags"]["purpose"] == "eventbridge-scheduler-dlq"


def test_staging_terraform_owns_durable_scheduled_operations():
    staging = TERRAFORM_ROOT / "staging"
    scheduled = (staging / "scheduled-operations.tf").read_text()
    variables = (staging / "variables.tf").read_text()
    outputs = (staging / "outputs.tf").read_text()

    for resource in (
        'resource "aws_kms_key" "schedule_dlq"',
        'resource "aws_kms_alias" "schedule_dlq"',
        'resource "aws_sqs_queue" "schedule_dlq"',
        'resource "aws_iam_role" "eventbridge_scheduler"',
        'resource "aws_scheduler_schedule" "operation"',
        'resource "aws_cloudwatch_metric_alarm" "job_queue"',
        'resource "aws_cloudwatch_metric_alarm" "schedule_dlq"',
    ):
        assert resource in scheduled

    for exact_name in (
        "aiw-audit-schedule-dlq",
        "aiw-analytics-schedule-dlq",
        "aiw-dedicated-audit-chain-nightly",
        "aiw-dedicated-analytics-delivery-hourly",
        "aiw-job-queue-failed-permanent",
        "aiw-job-queue-stale-leases",
        "aiw-audit-schedule-dlq-visible",
        "aiw-analytics-schedule-dlq-visible",
    ):
        assert exact_name in scheduled

    assert 'variable "scheduled_operations_enabled"' in variables
    assert "default     = false" in variables
    assert 'variable "audit_task_definition_arn"' in variables
    assert 'variable "analytics_delivery_task_definition_arn"' in variables
    assert 'variable "dedicated_tenant_id"' in variables
    assert 'check "scheduled_task_definition_revisions_are_explicit"' not in scheduled
    schedule_enablement = variables.split(
        'variable "scheduled_operations_enabled"', maxsplit=1
    )[1].split('variable "audit_task_definition_arn"', maxsplit=1)[0]
    assert "validation {" in schedule_enablement
    assert "condition = !var.scheduled_operations_enabled || (" in schedule_enablement
    assert "var.audit_task_definition_arn != null" in schedule_enablement
    assert (
        "var.analytics_delivery_task_definition_arn != null"
        in schedule_enablement
    )
    assert (
        'error_message = "scheduled_operations_enabled requires exact audit '
        'and analytics task-definition revision ARNs."' in schedule_enablement
    )
    assert (
        "for_each = var.scheduled_operations_enabled "
        "? local.scheduled_operations : {}"
    ) in scheduled
    assert "var.audit_task_definition_arn" in scheduled
    assert "var.analytics_delivery_task_definition_arn" in scheduled
    assert 'task-definition/aiw-dedicated-audit-verify:[0-9]+$' in variables
    assert 'task-definition/aiw-dedicated-analytics-delivery:[0-9]+$' in variables

    for action in (
        "ecs:RunTask",
        "iam:PassRole",
        "sqs:SendMessage",
        "kms:Decrypt",
        "kms:GenerateDataKey",
    ):
        assert f'"{action}"' in scheduled
    assert 'variable = "ecs:cluster"' in scheduled
    assert 'values   = [aws_ecs_cluster.main.arn]' in scheduled
    assert 'variable = "iam:PassedToService"' in scheduled
    assert 'values   = ["ecs-tasks.amazonaws.com"]' in scheduled
    assert 'variable = "aws:SourceArn"' in scheduled
    assert "schedule-group/default" in scheduled

    for output in (
        "eventbridge_scheduler_role_arn",
        "schedule_dlq_kms_key_arn",
        "schedule_dlq_arns",
        "scheduled_operation_arns",
        "scheduled_operation_alarm_arns",
    ):
        assert f'output "{output}"' in outputs


def test_schedule_dlq_kms_key_and_queues_explicitly_pin_operator_policy_tags():
    scheduled = (
        TERRAFORM_ROOT / "staging/scheduled-operations.tf"
    ).read_text()
    kms_key = scheduled.split(
        'resource "aws_kms_key" "schedule_dlq"', maxsplit=1
    )[1].split('resource "aws_kms_alias" "schedule_dlq"', maxsplit=1)[0]
    queues = scheduled.split(
        'resource "aws_sqs_queue" "schedule_dlq"', maxsplit=1
    )[1].split(
        'data "aws_iam_policy_document" "eventbridge_scheduler_assume_role"',
        maxsplit=1,
    )[0]

    # The governance CreateKey tag allowlist (environment, managed-by, owner,
    # project) rejects extra resource-level tag keys on KMS keys, so the DLQ
    # key must carry no tags block and rely on provider default_tags.
    assert "tags" not in kms_key
    assert 'project     = "aiw"' in queues
    assert 'environment = "staging"' in queues
    assert 'service     = "aiw"' in queues
    assert 'purpose     = "eventbridge-scheduler-dlq"' in queues
    assert "schedule    = each.value.schedule" in queues


def test_bootstrap_deployer_can_manage_only_named_scheduled_operations():
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    policy = (bootstrap / "deployment-scheduled-operations.tf").read_text()

    for action in (
        "sqs:CreateQueue",
        "sqs:DeleteQueue",
        "cloudwatch:PutMetricAlarm",
        "cloudwatch:DeleteAlarms",
        "cloudwatch:ListTagsForResource",
        "scheduler:CreateSchedule",
        "scheduler:UpdateSchedule",
        "scheduler:DeleteSchedule",
        "iam:CreateRole",
        "iam:PassRole",
    ):
        assert f'"{action}"' in policy
    for resource in (
        "aiw-audit-schedule-dlq",
        "aiw-analytics-schedule-dlq",
        "alarm:aiw-audit-schedule-dlq-visible",
        "alarm:aiw-analytics-schedule-dlq-visible",
        "alarm:aiw-job-queue-failed-permanent",
        "alarm:aiw-job-queue-stale-leases",
        "schedule/default/aiw-dedicated-audit-chain-nightly",
        "schedule/default/aiw-dedicated-analytics-delivery-hourly",
        "role/aiw-staging-eventbridge-scheduler",
    ):
        assert resource in policy
    assert 'variable = "iam:PassedToService"' in policy
    assert 'values   = ["scheduler.amazonaws.com"]' in policy
    read_alarms = policy.split(
        'sid       = "ReadNamedAlarmState"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'actions   = ["cloudwatch:DescribeAlarms"]' in read_alarms
    assert "resources = local.staging_schedule_alarm_arns" in read_alarms
    assert 'resources = ["*"]' not in read_alarms


def test_scheduler_template_role_can_use_the_dlq_kms_key():
    policy = _json(IAM_DEFINITIONS / "eventbridge-scheduler-permissions.json")
    statements = {statement["Sid"]: statement for statement in policy["Statement"]}

    kms = statements["UseScheduleDlqKmsKey"]
    assert kms["Action"] == ["kms:Decrypt", "kms:GenerateDataKey"]
    assert kms["Resource"] == "${AIW_SCHEDULE_DLQ_KMS_KEY_ARN}"


def test_aws_templates_do_not_include_bootstrap_token_envs():
    for path in [
        *TASK_DEFINITIONS.glob("*.json"),
        *SERVICE_DEFINITIONS.glob("*.json"),
        *SCHEDULE_DEFINITIONS.glob("*.json"),
        *IAM_DEFINITIONS.glob("*.json"),
        *SQS_DEFINITIONS.glob("*.json"),
        *CLOUDWATCH_DEFINITIONS.glob("*.json"),
    ]:
        text = path.read_text()
        assert "AIW_AUTH_BOOTSTRAP_TOKEN" not in text
        assert "AIW_BOOTSTRAP_TOKEN" not in text


def test_terraform_roots_pin_providers_and_use_native_s3_locking():
    roots = {
        path.name
        for path in TERRAFORM_ROOT.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    }
    assert roots == {"bootstrap", "staging"}

    for root_name in roots:
        root = TERRAFORM_ROOT / root_name
        versions = (root / "versions.tf").read_text()
        backend = (root / "backend.tf").read_text()
        provider = (root / "providers.tf").read_text()
        variables = (root / "variables.tf").read_text()
        lockfile = (root / ".terraform.lock.hcl").read_text()
        backend_example = (root / "backend.hcl.example").read_text()

        assert 'required_version = "= 1.16.4"' in versions
        assert 'version = "= 6.67.0"' in versions
        assert 'provider "registry.terraform.io/hashicorp/aws"' in lockfile
        assert 'version     = "6.67.0"' in lockfile
        assert "dynamodb" not in backend.lower()
        assert "allowed_account_ids = [var.aws_account_id]" in provider
        assert 'variable "aws_account_id"' in variables
        _assert_hcl_assignment(variables, "default", '"us-east-1"')
        assert 'allowed_account_ids = ["123456789012"]' in backend_example
        _assert_hcl_assignment(backend_example, "region", '"us-east-1"')
        assert "us-west-2" not in backend_example
        assert re.search(r"use_lockfile\s*=\s*true", backend_example)
        assert "dynamodb" not in backend_example.lower()

    bootstrap_root = TERRAFORM_ROOT / "bootstrap"
    bootstrap_backend = (bootstrap_root / "backend.tf").read_text()
    bootstrap_s3_example = (
        bootstrap_root / "backend.s3.tf.example"
    ).read_text()
    assert 'backend "s3"' not in bootstrap_backend
    assert 'backend "s3"' in bootstrap_s3_example
    assert "use_lockfile = true" in bootstrap_s3_example

    staging_backend = (TERRAFORM_ROOT / "staging" / "backend.tf").read_text()
    assert 'backend "s3"' in staging_backend
    assert "use_lockfile = true" in staging_backend

    bootstrap_variables = (
        bootstrap_root / "variables.tf"
    ).read_text()
    bootstrap_state = (bootstrap_root / "state.tf").read_text()
    bootstrap_iam = "\n".join(
        path.read_text()
        for path in sorted(bootstrap_root.glob("*.tf"))
    )
    bootstrap_security = (
        bootstrap_root / "deployment-security.tf"
    ).read_text()
    bootstrap_foundation = (bootstrap_root / "iam.tf").read_text()
    assert 'variable "trusted_deployer_principal_arn"' in bootstrap_variables
    assert 'resource "aws_s3_bucket" "terraform_state"' in bootstrap_state
    assert 'prevent_destroy = true' in bootstrap_state
    assert (
        'resource "aws_s3_bucket_public_access_block" "terraform_state"'
        in bootstrap_state
    )
    for setting in (
        "block_public_acls",
        "block_public_policy",
        "ignore_public_acls",
        "restrict_public_buckets",
    ):
        _assert_hcl_assignment(bootstrap_state, setting, "true")
    _assert_hcl_assignment(bootstrap_state, "status", '"Enabled"')
    _assert_hcl_assignment(bootstrap_state, "sse_algorithm", '"aws:kms"')
    assert (
        "kms_master_key_id = aws_kms_key.terraform_state.arn"
        in bootstrap_state
    )
    assert 'sid    = "DenyInsecureTransport"' in bootstrap_state
    assert 'sid    = "DenyIncorrectEncryptionHeader"' in bootstrap_state
    assert "var.trusted_deployer_principal_arn" in bootstrap_foundation
    assert 'identifiers = ["*"]' not in bootstrap_foundation
    assert 'actions = ["sts:AssumeRole"]' in bootstrap_foundation
    assert '"s3:CreateBucket"' in bootstrap_iam
    assert '"s3:DeleteBucketEncryption"' in bootstrap_iam
    assert '"s3:DeleteBucketOwnershipControls"' in bootstrap_iam
    assert '"s3:DeletePublicAccessBlock"' in bootstrap_iam
    assert '"kms:CreateKey"' in bootstrap_iam
    assert '"kms:CreateGrant"' in bootstrap_iam
    assert '"kms:RetireGrant"' in bootstrap_iam
    assert '"route53:GetChange"' in bootstrap_iam
    assert '"iam:CreateServiceLinkedRole"' in bootstrap_iam
    log_groups = (bootstrap_root / "deployment-compute.tf").read_text().split(
        'sid = "ManageStagingLogGroups"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    for action in ("logs:PutMetricFilter", "logs:DeleteMetricFilter", "logs:DescribeMetricFilters"):
        assert f'"{action}"' in log_groups
    assert "log-group:/aiw/staging/*" in log_groups
    assert 'resources = ["*"]' not in log_groups
    assert '"secretsmanager:*"' not in bootstrap_iam
    assert '"ec2:*"' not in bootstrap_iam
    assert '"ecs:*"' not in bootstrap_iam
    for service in (
        "budgets",
        "ce",
        "ecr",
        "elasticache",
        "elasticloadbalancing",
        "logs",
        "rds",
        "sns",
    ):
        assert f'"{service}:*"' not in bootstrap_iam
    for scoped_resource in (
        "repository/aiw-api",
        "repository/aiw-app",
        "db:aiw-staging-postgres",
        "replicationgroup:aiw-staging-valkey",
        "loadbalancer/app/aiw-staging/",
        "log-group:/aiw/staging/*",
        "aiw-staging-alerts",
    ):
        assert scoped_resource in bootstrap_iam
    assert '"iam:PassedToService"' in bootstrap_iam
    assert '"iam:DeleteRolePermissionsBoundary"' not in bootstrap_iam
    assert (
        "role/aiw-staging-terraform-deployer"
        not in bootstrap_security
    )
    assert "role/aiw-staging-*" not in bootstrap_security
    for role_name in (
        "runtime-execution",
        "first-boot-execution",
        "runtime-task",
        "app-task",
        "first-boot-task",
    ):
        assert f"role/aiw-staging-{role_name}" in bootstrap_security
    create_network_policy = bootstrap_foundation.split(
        'sid = "CreateTaggedStagingNetwork"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'variable = "aws:RequestTag/project"' in create_network_policy
    assert 'variable = "aws:RequestTag/environment"' in create_network_policy
    assert 'resources = ["*"]' not in create_network_policy
    network_dependencies_policy = bootstrap_foundation.split(
        'sid = "UseTaggedStagingNetworkDependencies"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    for resource_type in ("elastic-ip", "subnet", "vpc"):
        assert f":{resource_type}/*" in network_dependencies_policy
    assert (
        'variable = "ec2:ResourceTag/project"'
        in network_dependencies_policy
    )
    assert (
        'variable = "ec2:ResourceTag/environment"'
        in network_dependencies_policy
    )
    security_group_rule_policy = bootstrap_foundation.split(
        'sid = "CreateTaggedStagingSecurityGroupRules"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert "security-group-rule/*" in security_group_rule_policy
    assert '"ec2:AuthorizeSecurityGroupEgress"' in security_group_rule_policy
    assert '"ec2:AuthorizeSecurityGroupIngress"' in security_group_rule_policy
    assert 'variable = "aws:RequestTag/project"' in security_group_rule_policy
    mutate_network_policy = bootstrap_foundation.split(
        'sid = "MutateTaggedStagingNetwork"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert '"ec2:DeleteVpc"' in mutate_network_policy
    assert 'variable = "ec2:ResourceTag/project"' in mutate_network_policy
    assert (
        'variable = "ec2:ResourceTag/environment"'
        in mutate_network_policy
    )
    assert 'resource "aws_iam_policy" "staging_task_boundary"' in bootstrap_iam
    # The task boundary caps runtime tasks at the operations bucket; the ALB
    # log bucket is written only by the ELB service account and managed only
    # by the deployment role.
    boundary_bucket_policy = bootstrap_iam.split(
        'sid = "UseOperationalBucket"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert "aiw-staging-operations-" in boundary_bucket_policy
    assert "alb-logs" not in boundary_bucket_policy
    deployment_bucket_policy = bootstrap_iam.split(
        'sid = "StagingOperationalBucket"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert "aiw-staging-alb-logs-" in deployment_bucket_policy
    assert '"s3:PutLifecycleConfiguration"' in deployment_bucket_policy
    create_keys_policy = bootstrap_security.split(
        'sid = "CreateTaggedStagingKeys"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert '"kms:CreateKey"' in create_keys_policy
    assert '"kms:TagResource"' in create_keys_policy
    assert 'variable = "aws:RequestTag/project"' in create_keys_policy
    assert 'variable = "aws:RequestTag/environment"' in create_keys_policy
    assert 'variable = "aws:TagKeys"' in create_keys_policy
    service_teardown_policy = bootstrap_iam.split(
        'sid = "ScaleStagingServicesToZero"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    for service_name in (
        "aiw-dedicated-api",
        "aiw-dedicated-worker",
        "aiw-dedicated-app",
    ):
        assert (
            f"service/aiw-staging/{service_name}"
            in service_teardown_policy
        )
    assert 'resources = ["*"]' not in service_teardown_policy
    list_tasks_policy = bootstrap_iam.split(
        'sid       = "ListStagingTasks"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'actions   = ["ecs:ListTasks"]' in list_tasks_policy
    assert 'variable = "ecs:cluster"' in list_tasks_policy
    assert "cluster/aiw-staging" in list_tasks_policy
    stop_tasks_policy = bootstrap_iam.split(
        'sid = "StopStagingTasks"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert '"ecs:DescribeTasks"' in stop_tasks_policy
    assert '"ecs:StopTask"' in stop_tasks_policy
    assert "task/aiw-staging/*" in stop_tasks_policy
    assert 'resources = ["*"]' not in stop_tasks_policy
    delete_schedules_policy = bootstrap_iam.split(
        'sid = "ManageNamedStagingSchedules"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert '"scheduler:DeleteSchedule"' in delete_schedules_policy
    assert '"scheduler:GetSchedule"' in delete_schedules_policy
    assert 'resources = ["*"]' not in delete_schedules_policy
    assert "resources = local.staging_schedule_arns" in delete_schedules_policy
    assert (
        "schedule/default/aiw-dedicated-analytics-delivery-hourly"
        in bootstrap_iam
    )
    assert (
        "schedule/default/aiw-dedicated-audit-chain-nightly"
        in bootstrap_iam
    )
    for service_name in (
        "elasticloadbalancing.amazonaws.com",
        "rds.amazonaws.com",
        "elasticache.amazonaws.com",
    ):
        assert f'"{service_name}"' in bootstrap_iam


def test_bootstrap_managed_policies_enforce_size_and_split_rds_monitoring_scope():
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    security = (bootstrap / "deployment-security.tf").read_text()
    data = (bootstrap / "deployment-data.tf").read_text()

    for policy_name, policy in (
        ("deployment_security", security),
        ("deployment_data", data),
    ):
        assert (
            f"length(data.aws_iam_policy_document.{policy_name}.minified_json) <= 6144"
            in policy
        )

    for statement_sid in (
        "CreateRdsMonitoringRole",
        "ManageRdsMonitoringRole",
        "PassRdsMonitoringRoleOnlyToRds",
    ):
        assert statement_sid in data
        assert statement_sid not in security


def test_bootstrap_data_policy_covers_rds_parameter_group_and_role_refresh():
    data = (
        TERRAFORM_ROOT / "bootstrap" / "deployment-data.tf"
    ).read_text()

    parameter_group = data.split(
        'sid = "ManageStagingDatabaseParameterGroup"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    for action in (
        "rds:AddTagsToResource",
        "rds:CreateDBParameterGroup",
        "rds:DeleteDBParameterGroup",
        "rds:DescribeDBParameterGroups",
        "rds:DescribeDBParameters",
        "rds:ListTagsForResource",
        "rds:ModifyDBParameterGroup",
        "rds:RemoveTagsFromResource",
        "rds:ResetDBParameterGroup",
    ):
        assert f'"{action}"' in parameter_group
    assert "pg:aiw-staging-postgres18" in parameter_group

    database = data.split(
        'sid = "ManageStagingDatabase"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert "pg:aiw-staging-postgres18" in database

    monitoring_role = data.split(
        'sid = "ManageRdsMonitoringRole"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    for action in (
        "iam:GetRolePolicy",
        "iam:ListInstanceProfilesForRole",
        "iam:ListRolePolicies",
    ):
        assert f'"{action}"' in monitoring_role

    pass_role = data.split(
        'sid       = "PassRdsMonitoringRoleOnlyToRds"',
        maxsplit=1,
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'values   = ["rds.amazonaws.com"]' in pass_role
    assert "monitoring.rds.amazonaws.com" not in pass_role


def test_staging_ecs_task_trust_is_bound_to_account_and_ecs_source():
    iam = (TERRAFORM_ROOT / "staging" / "iam.tf").read_text()
    trust = iam.split(
        'data "aws_iam_policy_document" "ecs_tasks_assume_role"',
        maxsplit=1,
    )[1].split('\nresource "aws_iam_role"', maxsplit=1)[0]

    assert 'variable = "aws:SourceAccount"' in trust
    assert "values   = [var.aws_account_id]" in trust
    assert 'variable = "aws:SourceArn"' in trust
    assert (
        'values   = ["arn:aws:ecs:${var.aws_region}:'
        '${var.aws_account_id}:*"]'
        in trust
    )


def test_workload_operator_tags_only_dedicated_services_during_creation():
    operator = (
        TERRAFORM_ROOT / "bootstrap" / "workload-operator.tf"
    ).read_text()

    tag_created_services = operator.split(
        'sid       = "TagCreatedStagingServices"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]

    assert 'actions   = ["ecs:TagResource"]' in tag_created_services
    assert "resources = local.workload_service_arns" in tag_created_services
    assert 'variable = "ecs:CreateAction"' in tag_created_services
    assert 'values   = ["CreateService"]' in tag_created_services
    assert 'variable = "aws:RequestTag/project"' in tag_created_services
    assert 'values   = ["aiw"]' in tag_created_services
    assert 'variable = "aws:RequestTag/environment"' in tag_created_services
    assert 'values   = ["staging"]' in tag_created_services
    assert 'test     = "ForAllValues:StringEquals"' in tag_created_services
    assert 'variable = "aws:TagKeys"' in tag_created_services
    assert 'values   = ["environment", "project"]' in tag_created_services

    operate_services = operator.split(
        'sid = "OperateTaggedStagingServices"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert '"ecs:TagResource"' not in operate_services


def test_synthetic_staff_handoff_has_exact_terraform_and_operator_iam_scope():
    staging = TERRAFORM_ROOT / "staging"
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    secrets = (staging / "secrets.tf").read_text()
    iam = (staging / "iam.tf").read_text()
    outputs = (staging / "outputs.tf").read_text()
    task_boundary = (bootstrap / "iam.tf").read_text()
    operator = (bootstrap / "workload-operator.tf").read_text()

    assert 'resource "aws_secretsmanager_secret" "synthetic_staff_token"' in secrets
    assert 'name                    = "aiw/staging/synthetic-staff-token"' in secrets
    assert 'resource "aws_secretsmanager_secret_version" "synthetic_staff_token"' not in secrets
    assert 'output "synthetic_staff_token_secret_arn"' in outputs
    assert "aws_secretsmanager_secret.synthetic_staff_token.arn" in outputs

    task_policy = iam.split(
        'data "aws_iam_policy_document" "synthetic_staff_task"',
        maxsplit=1,
    )[1].split(
        '\nresource "aws_iam_role_policy" "synthetic_staff_task"',
        maxsplit=1,
    )[0]
    assert '"secretsmanager:PutSecretValue"' in task_policy
    assert "aws_secretsmanager_secret.synthetic_staff_token.arn" in task_policy
    assert '"secretsmanager:GetSecretValue"' not in task_policy
    assert '"kms:Decrypt"' in task_policy
    assert '"kms:GenerateDataKey"' in task_policy
    assert 'variable = "kms:ViaService"' in task_policy
    assert 'values   = ["secretsmanager.${var.aws_region}.amazonaws.com"]' in task_policy
    assert 'variable = "kms:EncryptionContext:SecretARN"' in task_policy
    assert "aws_secretsmanager_secret.synthetic_staff_token.arn" in task_policy

    execution_policy = iam.split(
        'data "aws_iam_policy_document" "synthetic_staff_execution_secrets"',
        maxsplit=1,
    )[1].split(
        '\nresource "aws_iam_role_policy" "runtime_execution_secrets"',
        maxsplit=1,
    )[0]
    assert 'runtime["database-url"].arn' in execution_policy
    assert 'runtime["database-owner-url"].arn' not in execution_policy
    assert 'runtime["runtime-password"].arn' not in execution_policy
    assert 'synthetic_staff_token.arn' not in execution_policy

    first_boot_policy = iam.split(
        'resource "aws_iam_role" "first_boot_task"', maxsplit=1
    )[1].split(
        'resource "aws_iam_role" "synthetic_staff_task"', maxsplit=1
    )[0]
    assert '"secretsmanager:PutSecretValue"' not in first_boot_policy

    assert "secret:aiw/staging/synthetic-staff-token-*" in task_boundary
    assert '"secretsmanager:PutSecretValue"' in task_boundary
    assert '"aiw-dedicated-synthetic-staff-bootstrap"' in operator
    assert 'role/aiw-staging-synthetic-staff-execution' in operator
    assert 'role/aiw-staging-synthetic-staff-task' in operator
    operator_handoff = operator.split(
        'sid       = "ReadSyntheticStaffTokenHandoff"', maxsplit=1
    )[1].split("\n  statement {", maxsplit=1)[0]
    assert 'actions   = ["secretsmanager:GetSecretValue"]' in operator_handoff
    assert "secret:aiw/staging/synthetic-staff-token-*" in operator_handoff
    assert 'resources = ["*"]' not in operator_handoff


def test_runtime_created_ecs_resources_carry_operator_policy_tags():
    expected_tags = [
        {"key": "project", "value": "aiw"},
        {"key": "environment", "value": "staging"},
    ]
    for path in sorted(TASK_DEFINITIONS.glob("*.json")):
        assert _json(path)["tags"] == expected_tags
    for path in sorted(SERVICE_DEFINITIONS.glob("*.json")):
        assert _json(path)["tags"] == expected_tags


def test_staging_terraform_network_is_private_and_tags_nat_cost_leaks():
    staging = TERRAFORM_ROOT / "staging"
    locals_tf = (staging / "locals.tf").read_text()
    networking = (staging / "networking.tf").read_text()
    security = (staging / "security-groups.tf").read_text()

    assert "slice(data.aws_availability_zones.available.names, 0, 2)" in locals_tf
    assert 'resource "aws_subnet" "public"' in networking
    assert 'resource "aws_subnet" "private"' in networking
    assert 'resource "aws_subnet" "data"' in networking
    assert "for_each = local.public_subnets" in networking
    assert "for_each = local.private_subnets" in networking
    assert "for_each = local.data_subnets" in networking
    assert 'resource "aws_internet_gateway" "main"' in networking
    assert networking.count('resource "aws_eip" "nat"') == 1
    assert networking.count('resource "aws_nat_gateway" "main"') == 1
    assert "subnet_id     = aws_subnet.public[local.azs[0]].id" in networking
    assert re.search(
        r"gateway_id\s*=\s*aws_internet_gateway\.main\.id",
        networking,
    )
    assert re.search(
        r"nat_gateway_id\s*=\s*aws_nat_gateway\.main\.id",
        networking,
    )

    for resource_name in ('aws_eip" "nat', 'aws_nat_gateway" "main'):
        resource_start = networking.index(f'resource "{resource_name}"')
        resource_excerpt = networking[resource_start : resource_start + 600]
        assert 'project     = "aiw"' in resource_excerpt
        assert 'environment = "staging"' in resource_excerpt
        assert "owner       = var.owner" in resource_excerpt

    assert 'resource "aws_security_group" "alb"' in security
    assert 'resource "aws_security_group" "app"' in security
    assert 'resource "aws_security_group" "api"' in security
    assert 'resource "aws_security_group" "worker"' in security
    assert 'resource "aws_security_group" "database"' in security
    assert 'resource "aws_security_group" "cache"' in security
    assert re.search(r"cidr_ipv4\s*=\s*each\.value", security)
    assert 'resource "aws_vpc_security_group_ingress_rule" "alb_https_from_nat"' in security
    assert '"${aws_eip.nat.public_ip}/32"' in security
    assert security.count(
        "referenced_security_group_id = aws_security_group.alb.id"
    ) == 2
    assert security.count(
        "referenced_security_group_id = aws_security_group.api.id"
    ) >= 2
    assert security.count(
        "referenced_security_group_id = aws_security_group.worker.id"
    ) >= 2
    ingress_blocks = security.split(
        'resource "aws_vpc_security_group_ingress_rule"'
    )[1:]
    assert ingress_blocks
    for block in ingress_blocks:
        assert 'cidr_ipv4 = "0.0.0.0/0"' not in block.split(
            '\nresource "',
            maxsplit=1,
        )[0]


def test_staging_public_alb_ingress_is_explicit_and_unambiguous():
    staging = TERRAFORM_ROOT / "staging"
    variables = (staging / "variables.tf").read_text()
    locals_tf = (staging / "locals.tf").read_text()
    tfvars_example = (staging / "terraform.tfvars.example").read_text()

    assert 'variable "public_alb_ingress_enabled"' in variables
    public_ingress_variable = variables.split(
        'variable "public_alb_ingress_enabled"',
        maxsplit=1,
    )[1].split("\n}", maxsplit=1)[0]
    _assert_hcl_assignment(public_ingress_variable, "default", "false")
    assert re.search(
        r'alb_ingress_cidrs\s*=\s*var\.public_alb_ingress_enabled\s*\?\s*'
        r'toset\(\["0\.0\.0\.0/0"\]\)',
        locals_tf,
    )
    assert (
        "var.public_alb_ingress_enabled || var.alb_ingress_cidrs != null"
        in locals_tf
    )
    assert (
        "!var.public_alb_ingress_enabled || var.alb_ingress_cidrs == null"
        in variables
    )
    assert "public_alb_ingress_enabled = false" in tfvars_example


def test_staging_storage_allows_kms_multipart_uploads():
    staging = TERRAFORM_ROOT / "staging"
    storage = (staging / "storage.tf").read_text()
    iam = (staging / "iam.tf").read_text()
    deny = storage.split('"DenyIncorrectEncryptionHeader"', 1)[1].split("\n  }", 1)[0]
    _assert_hcl_assignment(deny, "effect", '"Deny"')
    _assert_hcl_assignment(deny, "actions", '["s3:PutObject"]')
    conditions = re.findall(r"condition\s*\{([^}]+)\}", deny)
    assert len(conditions) == 2
    for condition, operator, values in zip(conditions, ["StringNotEquals", "Null"], ['["aws:kms"]', '["false"]']):
        _assert_hcl_assignment(condition, "test", f'"{operator}"')
        _assert_hcl_assignment(condition, "variable", '"s3:x-amz-server-side-encryption"')
        _assert_hcl_assignment(condition, "values", values)
    _assert_hcl_assignment(storage, "sse_algorithm", '"aws:kms"')
    upload_grant = next(block for block in iam.split("statement {") if '"s3:PutObject"' in block)
    assert '"s3:AbortMultipartUpload"' in upload_grant
    assert '"s3:PutObjectTagging"' in upload_grant
    assert '"s3:DeleteObject"' in upload_grant


def test_staging_terraform_data_plane_matches_synthetic_contract():
    staging = TERRAFORM_ROOT / "staging"
    rds = (staging / "rds.tf").read_text()
    cache = (staging / "cache.tf").read_text()
    ecr = (staging / "ecr.tf").read_text()
    storage = (staging / "storage.tf").read_text()
    ecs = (staging / "ecs.tf").read_text()
    secrets = (staging / "secrets.tf").read_text()

    assert 'resource "aws_db_instance" "main"' in rds
    for key, value in {
        "engine": '"postgres"',
        "engine_version": '"18.4"',
        "instance_class": '"db.t4g.medium"',
        "allocated_storage": "20",
        "storage_type": '"gp3"',
        "multi_az": "false",
        "backup_retention_period": "7",
        "publicly_accessible": "false",
        "storage_encrypted": "true",
        "manage_master_user_password": "true",
    }.items():
        _assert_hcl_assignment(rds, key, value)
    assert "[aws_security_group.database.id]" in rds
    assert "[for subnet in aws_subnet.data : subnet.id]" in rds
    _assert_hcl_assignment(rds, "performance_insights_enabled", "true")
    _assert_hcl_assignment(rds, "performance_insights_retention_period", "7")
    _assert_hcl_assignment(rds, "monitoring_interval", "60")
    assert 'resource "aws_db_parameter_group" "main"' in rds
    force_ssl = re.split(r'name\s*=\s*"rds.force_ssl"', rds)[1].split("\n  }", 1)[0]
    _assert_hcl_assignment(force_ssl, "value", '"1"')
    _assert_hcl_assignment(force_ssl, "apply_method", '"pending-reboot"')
    _assert_hcl_assignment(rds, "name", '"shared_preload_libraries"')
    _assert_hcl_assignment(rds, "value", '"pg_stat_statements"')
    _assert_hcl_assignment(rds, "name", '"pg_stat_statements.track"')
    _assert_hcl_assignment(rds, "name", '"log_min_duration_statement"')
    _assert_hcl_assignment(rds, "enabled_cloudwatch_logs_exports", '["postgresql"]')
    slow_log = re.split(r'name\s*=\s*"log_min_duration_statement"', rds)[1].split("\n  }", 1)[0]
    _assert_hcl_assignment(slow_log, "value", '"1000"')
    _assert_hcl_assignment(slow_log, "apply_method", '"immediate"')
    for parameter in ("log_parameter_max_length", "log_parameter_max_length_on_error"):
        block = re.split(rf'name\s*=\s*"{parameter}"', rds)[1].split("\n  }", 1)[0]
        _assert_hcl_assignment(block, "value", '"0"')
    verbosity = re.split(r'name\s*=\s*"log_error_verbosity"', rds)[1].split("\n  }", 1)[0]
    _assert_hcl_assignment(verbosity, "value", '"terse"')
    _assert_hcl_assignment(verbosity, "apply_method", '"immediate"')
    log_group = rds.split('resource "aws_cloudwatch_log_group" "postgresql" {', 1)[1].split("\n}", 1)[0]
    _assert_hcl_assignment(log_group, "name", '"/aws/rds/instance/${local.name_prefix}-postgres/postgresql"')
    _assert_hcl_assignment(log_group, "retention_in_days", "14")
    _assert_hcl_assignment(log_group, "kms_key_id", "aws_kms_key.logs.arn")
    assert "aws_cloudwatch_log_group.postgresql]" in rds
    assert 'resource "aws_iam_role" "rds_enhanced_monitoring"' in rds
    assert "monitoring.rds.amazonaws.com" in rds

    assert 'resource "aws_elasticache_replication_group" "main"' in cache
    for key, value in {
        "engine": '"valkey"',
        "engine_version": '"9.1"',
        "node_type": '"cache.t4g.small"',
        "num_cache_clusters": "1",
        "automatic_failover_enabled": "false",
        "multi_az_enabled": "false",
        "transit_encryption_enabled": "true",
        "transit_encryption_mode": '"required"',
        "at_rest_encryption_enabled": "true",
        "auth_token": "var.valkey_auth_token",
        "auth_token_update_strategy": '"SET"',
    }.items():
        _assert_hcl_assignment(cache, key, value)
    assert "[aws_security_group.cache.id]" in cache
    assert "[for subnet in aws_subnet.data : subnet.id]" in cache

    assert 'for_each = toset(["api", "app"])' in ecr
    assert ecr.count('resource "aws_ecr_repository" "service"') == 1
    _assert_hcl_assignment(ecr, "image_tag_mutability", '"IMMUTABLE"')
    _assert_hcl_assignment(ecr, "scan_on_push", "true")
    _assert_hcl_assignment(ecr, "encryption_type", '"KMS"')
    assert '"worker"' not in ecr

    assert 'resource "aws_s3_bucket" "operations"' in storage
    assert 'resource "aws_s3_bucket_public_access_block" "operations"' in storage
    _assert_hcl_assignment(storage, "status", '"Enabled"')
    _assert_hcl_assignment(storage, "sse_algorithm", '"aws:kms"')
    _assert_hcl_assignment(storage, "restrict_public_buckets", "true")

    assert 'resource "aws_ecs_cluster" "main"' in ecs
    assert 'name  = "containerInsights"' in ecs
    assert 'value = "enabled"' in ecs
    assert 'resource "aws_cloudwatch_log_group" "task"' in ecs
    assert 'for_each = toset(["api", "app", "worker", "operations", "telemetry"])' in ecs
    _assert_hcl_assignment(ecs, "retention_in_days", "1096")
    env_example = (AWS_DEPLOY / ".env.example").read_text()
    for name in ("API", "APP", "WORKER", "OPERATIONS"):
        assert f"AIW_{name}_AWSLOGS_GROUP=/aiw/staging/{name.lower()}" in env_example
    expected_log_variable = {
        "api": "AIW_API_AWSLOGS_GROUP",
        "app": "AIW_APP_AWSLOGS_GROUP",
        "worker": "AIW_WORKER_AWSLOGS_GROUP",
        "analytics-delivery": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "audit-verify": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "bootstrap": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "migration-head-check": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "migrations": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "runtime-role-check": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "runtime-role-provision": "AIW_OPERATIONS_AWSLOGS_GROUP",
        "synthetic-staff-bootstrap": "AIW_OPERATIONS_AWSLOGS_GROUP",
    }
    for task_name, variable_name in expected_log_variable.items():
        options = _container(task_name)["logConfiguration"]["options"]
        assert options["awslogs-group"] == f"${{{variable_name}}}"

    assert 'resource "aws_secretsmanager_secret" "runtime"' in secrets
    assert secrets.count(
        'resource "aws_secretsmanager_secret_version"'
    ) == 1
    assert "urlencode(var.valkey_auth_token)" in secrets


def test_staging_terraform_cost_edge_health_and_destroy_contract():
    staging = TERRAFORM_ROOT / "staging"
    versions = (staging / "versions.tf").read_text()
    variables = (staging / "variables.tf").read_text()
    providers = (staging / "providers.tf").read_text()
    locals_tf = (staging / "locals.tf").read_text()
    alb = (staging / "alb-dns.tf").read_text()
    observability = (staging / "observability.tf").read_text()
    iam = (staging / "iam.tf").read_text()
    secrets = (staging / "secrets.tf").read_text()
    outputs = (staging / "outputs.tf").read_text()
    readme = (staging / "README.md").read_text()
    makefile = (ROOT / "Makefile").read_text()
    arch = (ROOT / "architecture/frontend-and-deployment.md").read_text()
    root_ignore = (ROOT / ".gitignore").read_text()

    assert 'variable "deployment_role_arn"' in variables
    assert "role_arn     = var.deployment_role_arn" in providers
    assert 'source  = "hashicorp/http"' in versions
    assert 'version = "= 3.6.2"' in versions
    assert 'variable "alb_ingress_cidrs"' in variables
    assert 'regex("^[A-Za-z0-9!&#$^<>-]{16,128}$"' in variables
    _assert_hcl_assignment(variables, "default", "null")
    assert "tonumber(split(\"/\", cidr)[1]) >= 24" in variables
    assert 'data "http" "operator_ip"' in locals_tf
    _assert_hcl_assignment(
        locals_tf,
        "url",
        '"https://checkip.amazonaws.com/"',
    )
    assert "response_body" in locals_tf
    assert "/32" in locals_tf

    assert 'resource "aws_lb" "main"' in alb
    assert 'resource "aws_lb_target_group" "app"' in alb
    assert 'resource "aws_lb_target_group" "api"' in alb
    assert 'resource "aws_lb_listener" "http"' in alb
    assert 'resource "aws_lb_listener" "https"' in alb
    assert 'resource "aws_route53_record" "app"' in alb
    assert 'resource "aws_route53_record" "app_tenants"' in alb
    assert 'resource "aws_route53_record" "api"' in alb
    app_tenants = alb.split(
        'resource "aws_route53_record" "app_tenants"',
        maxsplit=1,
    )[1].split("\n}", maxsplit=1)[0]
    _assert_hcl_assignment(
        app_tenants,
        "name",
        '"*.${var.app_domain_name}"',
    )
    assert "name                   = aws_lb.main.dns_name" in app_tenants
    assert "zone_id                = aws_lb.main.zone_id" in app_tenants
    assert "evaluate_target_health = true" in app_tenants
    assert 'resource "aws_route53_record" "org_tenants"' in alb
    org_tenants = alb.split(
        'resource "aws_route53_record" "org_tenants"',
        maxsplit=1,
    )[1].split("\n}", maxsplit=1)[0]
    _assert_hcl_assignment(
        org_tenants,
        "name",
        '"*.${trimprefix(var.app_domain_name, "app.")}"',
    )
    _assert_hcl_assignment(
        org_tenants,
        "count",
        'startswith(var.app_domain_name, "app.") ? 1 : 0',
    )
    assert "name                   = aws_lb.main.dns_name" in org_tenants
    assert "zone_id                = aws_lb.main.zone_id" in org_tenants
    assert "evaluate_target_health = true" in org_tenants
    assert "wildcard tenant hostname under app_domain_name" in variables
    assert "parent-domain wildcard" in variables
    _assert_hcl_assignment(alb, "path", '"/health"')
    _assert_hcl_assignment(alb, "path", '"/v1/meta/ready"')
    _assert_hcl_assignment(alb, "type", '"redirect"')

    assert 'resource "aws_sns_topic" "staging_alerts"' in observability
    assert 'resource "aws_kms_key" "staging_alerts"' in observability
    assert (
        'resource "aws_sns_topic_subscription" "operator_email"'
        in observability
    )
    assert observability.count('"kms:Decrypt"') >= 2
    assert observability.count('"kms:GenerateDataKey*"') >= 2
    assert observability.count(
        'identifiers = ["cloudwatch.amazonaws.com"]'
    ) == 2
    assert (
        "arn:aws:cloudwatch:${var.aws_region}:"
        "${var.aws_account_id}:alarm:*"
    ) in observability
    assert "kms_master_key_id = aws_kms_key.staging_alerts.arn" in observability
    assert 'resource "aws_budgets_budget" "staging"' in observability
    _assert_hcl_assignment(observability, "limit_amount", '"225"')
    assert "for_each = toset([70, 90, 100])" in observability
    assert 'resource "aws_ce_anomaly_monitor" "services"' in observability
    assert (
        'resource "aws_ce_anomaly_subscription" "staging"'
        in observability
    )
    assert 'identifiers = ["budgets.amazonaws.com"]' in observability
    assert 'identifiers = ["costalerts.amazonaws.com"]' in observability
    assert "ANOMALY_TOTAL_IMPACT_ABSOLUTE" in observability

    assert 'resource "aws_iam_role" "runtime_execution"' in iam
    assert 'resource "aws_iam_role" "first_boot_execution"' in iam
    assert 'resource "aws_iam_role" "runtime_task"' in iam
    assert 'resource "aws_iam_role" "first_boot_task"' in iam
    assert 'resource "aws_iam_role" "synthetic_staff_execution"' in iam
    assert 'resource "aws_iam_role" "synthetic_staff_task"' in iam
    assert iam.count("permissions_boundary = local.task_permissions_boundary_arn") == 7
    assert "database-owner-url" not in iam
    assert "database-owner-url" not in secrets
    for output_name in (
        "alb_arn",
        "alb_dns_name",
        "alerts_topic_arn",
        "api_ecr_repository_url",
        "api_security_group_id",
        "app_ecr_repository_url",
        "app_security_group_id",
        "api_awslogs_group_name",
        "app_awslogs_group_name",
        "budget_name",
        "data_kms_key_arn",
        "ecs_cluster_arn",
        "ecs_cluster_name",
        "https_listener_arn",
        "operations_awslogs_group_name",
        "rds_instance_arn",
        "runtime_execution_role_arn",
        "first_boot_execution_role_arn",
        "synthetic_staff_execution_role_arn",
        "synthetic_staff_task_role_arn",
        "worker_awslogs_group_name",
        "worker_security_group_id",
    ):
        assert f'output "{output_name}"' in outputs

    destroy_target = makefile.split("staging-destroy:", maxsplit=1)[1].split(
        "\n\n",
        maxsplit=1,
    )[0]
    assert "CONFIRM_STAGING_DESTROY" in destroy_target
    assert "AWS_STAGING_DEPLOYMENT_ROLE_ARN" in makefile
    assert "sts assume-role" in destroy_target
    assert "sts get-caller-identity" in destroy_target
    assert "ecs describe-services" in destroy_target
    assert "AWS_STAGING_ECS_SERVICES" not in makefile
    assert "AWS_STAGING_SCHEDULES" not in makefile
    assert (
        "for service in aiw-dedicated-api aiw-dedicated-worker "
        "aiw-dedicated-app"
    ) in destroy_target
    assert (
        "for schedule in aiw-dedicated-analytics-delivery-hourly "
        "aiw-dedicated-audit-chain-nightly"
    ) in destroy_target
    assert "ACTIVE" in destroy_target
    assert "MISSING" in destroy_target
    assert "ecs update-service" in destroy_target
    assert "ecs wait services-inactive" in destroy_target
    assert (
        'for service in "$${draining_services[@]}"'
        in destroy_target
    )
    assert "scheduler get-schedule" in destroy_target
    assert "scheduler delete-schedule" in destroy_target
    assert "ResourceNotFoundException" in destroy_target
    assert "ecs list-tasks" in destroy_target
    assert "while read -r -a task_page" in destroy_target
    assert "for task_scan in {1..12}" in destroy_target
    assert "empty_task_scans >= 3" in destroy_target
    assert "15 * empty_task_scans" in destroy_target
    assert "45-second visibility window" in destroy_target
    assert "-target=aws_route53_record.app_tenants" in destroy_target
    assert "ecs stop-task" in destroy_target
    assert "ecs wait tasks-stopped" in destroy_target
    assert "AWS_STAGING_REGION" in makefile
    assert '--region "$(AWS_STAGING_REGION)"' in destroy_target
    assert "--desired-count 0" in destroy_target
    assert "terraform -chdir=" in destroy_target
    assert "destroy" in destroy_target
    assert "aws_db_instance.main" in destroy_target
    assert "aws_elasticache_replication_group.main" in destroy_target
    assert "aws_nat_gateway.main" in destroy_target
    assert "aws_eip.nat" in destroy_target
    assert "-auto-approve" not in destroy_target

    assert "Gate H" in readme
    assert "Valkey AUTH token" in readme
    assert "Multi-AZ" in readme
    assert "redundan" in readme.lower()
    assert "staging-destroy" in readme
    assert re.search(r"confirm the email\s+subscription", readme)
    assert "deploy/aws/terraform/bootstrap" in arch
    assert "deploy/aws/terraform/staging" in arch
    assert "terraform/elasticache" not in arch
    assert ".terraform/" in root_ignore
    assert "*.tfstate" in root_ignore
    assert "*.tfplan" in root_ignore
    assert "backend.hcl" in root_ignore
    assert "*.auto.tfvars" in root_ignore


def test_staging_waf_managed_rules_preserve_workspace_bodies():
    waf = (TERRAFORM_ROOT / "staging/waf.tf").read_text()
    rules = re.findall(r"(?ms)^  rule \{\n(.*?)^  \}", waf)
    assert len(rules) == 3
    for priority, (rule, group) in enumerate(zip(rules, (
        "AWSManagedRulesAmazonIpReputationList",
        "AWSManagedRulesKnownBadInputsRuleSet",
        "AWSManagedRulesCommonRuleSet",
    ), strict=True)):
        _assert_hcl_assignment(rule, "priority", str(priority))
        _assert_hcl_assignment(rule, "name", json.dumps(group))
        _assert_hcl_assignment(rule, "vendor_name", '"AWS"')
        assert re.search(r"override_action\s*\{\s*none\s*\{\s*\}", rule)
        _assert_hcl_assignment(rule, "cloudwatch_metrics_enabled", "true")
        _assert_hcl_assignment(rule, "sampled_requests_enabled", "true")
        assert re.search(r'metric_name\s*=\s*"aiw-staging-waf', rule)
    overrides = re.findall(r"(?ms)^        rule_action_override \{\n(.*?)^        \}", waf)
    assert [re.search(r'name\s*=\s*"([^"]+)"', override)[1] for override in overrides] == [
        "SizeRestrictions_BODY", "CrossSiteScripting_BODY", "GenericLFI_BODY",
        "GenericRFI_BODY", "EC2MetaDataSSRF_BODY",
    ]
    for override in overrides:
        assert re.search(r"action_to_use\s*\{\s*count\s*\{\s*\}", override)
    assert all(override in rules[2] for override in overrides)
    _assert_hcl_assignment(waf, "scope", '"REGIONAL"')
    assert re.search(r"default_action\s*\{\s*allow\s*\{\s*\}", waf)


def test_staging_waf_attaches_to_public_alb():
    waf = (TERRAFORM_ROOT / "staging/waf.tf").read_text()
    association = waf.split('resource "aws_wafv2_web_acl_association"', 1)[1].split("\n}", 1)[0]
    _assert_hcl_assignment(association, "resource_arn", "aws_lb.main.arn")
    _assert_hcl_assignment(association, "web_acl_arn", "aws_wafv2_web_acl.alb.arn")


def test_staging_waf_logs_only_blocked_and_counted_requests_with_shared_encryption():
    waf = (TERRAFORM_ROOT / "staging/waf.tf").read_text()
    log_group = waf.split('resource "aws_cloudwatch_log_group" "waf"', 1)[1].split("\n}", 1)[0]
    _assert_hcl_assignment(log_group, "name", '"aws-waf-logs-aiw-staging"')
    _assert_hcl_assignment(log_group, "retention_in_days", "30")
    _assert_hcl_assignment(log_group, "kms_key_id", "aws_kms_key.logs.arn")
    logging = waf.split('resource "aws_wafv2_web_acl_logging_configuration"', 1)[1]
    _assert_hcl_assignment(logging, "log_destination_configs", "[aws_cloudwatch_log_group.waf.arn]")
    _assert_hcl_assignment(logging, "resource_arn", "aws_wafv2_web_acl.alb.arn")
    _assert_hcl_assignment(logging, "default_behavior", '"DROP"')
    _assert_hcl_assignment(logging, "behavior", '"KEEP"')
    _assert_hcl_assignment(logging, "requirement", '"MEETS_ANY"')
    assert re.findall(r'action\s*=\s*"([^"]+)"', logging) == ["BLOCK", "COUNT"]
    ecs = (TERRAFORM_ROOT / "staging/ecs.tf").read_text()
    assert "log-group:aws-waf-logs-aiw-staging" in ecs


def test_staging_ecr_enhanced_scanning_covers_aiw_repositories():
    ecr = (TERRAFORM_ROOT / "staging/ecr.tf").read_text()
    registry = ecr.split('resource "aws_ecr_registry_scanning_configuration"', 1)[1]
    for key, value in {
        "scan_type": '"ENHANCED"', "scan_frequency": '"SCAN_ON_PUSH"',
        "filter": '"aiw-*"', "filter_type": '"WILDCARD"',
    }.items():
        _assert_hcl_assignment(registry, key, value)


def test_staging_guardduty_features_and_alert_delivery():
    guardduty = (TERRAFORM_ROOT / "staging/guardduty.tf").read_text()
    _assert_hcl_assignment(guardduty, "enable", "true")
    _assert_hcl_assignment(guardduty, "finding_publishing_frequency", '"FIFTEEN_MINUTES"')
    features = dict(re.findall(r'^\s*(\w+)\s*=\s*"(ENABLED|DISABLED)"', guardduty, re.M))
    assert features == {
        "RDS_LOGIN_EVENTS": "ENABLED", "S3_DATA_EVENTS": "DISABLED",
        "EKS_AUDIT_LOGS": "DISABLED", "EBS_MALWARE_PROTECTION": "DISABLED",
        "LAMBDA_NETWORK_LOGS": "DISABLED", "RUNTIME_MONITORING": "DISABLED",
    }
    _assert_hcl_assignment(guardduty, "detector_id", "aws_guardduty_detector.main.id")
    runtime = guardduty.split('dynamic "additional_configuration"', 1)[1].split("\n  }\n", 1)[0]
    assert 'each.key == "RUNTIME_MONITORING"' in runtime
    for sub in ("EC2_AGENT_MANAGEMENT", "ECS_FARGATE_AGENT_MANAGEMENT", "EKS_ADDON_MANAGEMENT"):
        assert f'"{sub}"' in runtime
    _assert_hcl_assignment(runtime, "status", "each.value")
    _assert_hcl_assignment(guardduty, "source", '["aws.guardduty"]')
    _assert_hcl_assignment(guardduty, "detail-type", '["GuardDuty Finding"]')
    assert 'numeric = [">=", 4]' in guardduty
    _assert_hcl_assignment(guardduty, "arn", "aws_sns_topic.staging_alerts.arn")
    _assert_hcl_assignment(guardduty, "rule", "aws_cloudwatch_event_rule.guardduty_findings.name")
    for field in ("severity", "type", "title", "account", "region"):
        assert f"<{field}>" in guardduty
    observability = (TERRAFORM_ROOT / "staging/observability.tf").read_text()
    publish = re.split(r'sid\s*=\s*"GuardDutyFindingsPublish"', observability)[1].split("\n}\n", 1)[0]
    _assert_hcl_assignment(publish, "actions", '["sns:Publish"]')
    _assert_hcl_assignment(publish, "identifiers", '["events.amazonaws.com"]')
    _assert_hcl_assignment(publish, "variable", '"aws:SourceArn"')
    _assert_hcl_assignment(publish, "values", "[aws_cloudwatch_event_rule.guardduty_findings.arn]")
    encryption = re.split(r'sid\s*=\s*"AllowEventBridgeEncryption"', observability)[1].split("\n}\n", 1)[0]
    _assert_hcl_assignment(encryption, "identifiers", '["events.amazonaws.com"]')
    assert '"kms:GenerateDataKey*"' in encryption
    assert '"kms:Decrypt"' in encryption


def test_bootstrap_protection_policy_grants_and_size_limit():
    bootstrap = TERRAFORM_ROOT / "bootstrap"
    protection = (bootstrap / "deployment-protection.tf").read_text()
    assert set(re.findall(r'sid\s*=\s*"([^"]+)"', protection)) == {
        "ManageStagingWebAcl", "ReadWebAclAssociation", "ReadWafCatalog",
        "ManageProtectionLogDelivery", "ManageRegistryScanning", "ManageInspectorScanning",
        "CreateAndListGuardDutyDetectors", "ManageGuardDutyDetector", "ManageStagingEventRules",
    }
    association = re.split(r'sid\s*=\s*"ReadWebAclAssociation"', protection)[1].split("\n  statement {", 1)[0]
    _assert_hcl_assignment(association, "actions", '["wafv2:GetWebACLForResource"]')
    assert "regional/webacl/*/*" in association
    manage = re.split(r'sid\s*=\s*"ManageStagingWebAcl"', protection)[1].split("\n  statement {", 1)[0]
    assert "wafv2:GetWebACLForResource" not in manage
    assert "length(data.aws_iam_policy_document.deployment_protection.minified_json) <= 6144" in protection
    _assert_hcl_assignment(protection, "name", '"aiw-staging-terraform-protection"')
    _assert_hcl_assignment(protection, "policy_arn", "aws_iam_policy.deployment_protection.arn")
    _assert_hcl_assignment(protection, "role", "aws_iam_role.deployment.name")
    for arn in (
        "regional/webacl/aiw-staging-*/*", "regional/managedruleset/*/*",
        ":detector/*", ":rule/aiw-staging-*",
    ):
        assert arn in protection
    for sid in (
        "ReadWafCatalog", "ManageProtectionLogDelivery",
        "ManageRegistryScanning", "CreateAndListGuardDutyDetectors",
    ):
        statement = re.split(rf'sid\s*=\s*"{sid}"', protection)[1].split("\n  statement {", 1)[0]
        _assert_hcl_assignment(statement, "variable", '"aws:RequestedRegion"')
    edge = (bootstrap / "deployment-edge.tf").read_text()
    assert '"elasticloadbalancing:SetWebAcl"' in edge
    compute = (bootstrap / "deployment-compute.tf").read_text()
    assert "log-group:aws-waf-logs-aiw-staging" in compute
    security = (bootstrap / "deployment-security.tf").read_text()
    for service in ("inspector2.amazonaws.com", "guardduty.amazonaws.com"):
        assert f'role/aws-service-role/{service}/*' in security
        assert f'"{service}"' in security


def test_staging_task_role_actions_are_allowed_by_permissions_boundary():
    def blocks(text, kind, resource_type):
        return dict(re.findall(
            rf'(?ms)^{kind}\s+"{resource_type}"\s+"([^"]+)"\s*\{{(.*?)^\}}', text,
        ))

    def allowed_actions(document):
        actions = set()
        statements = re.findall(r"(?ms)^  statement\s*\{(.*?)^  \}", document)
        assert statements, "Policy document has no parsed statements"
        for statement in statements:
            effect = re.search(r'(?m)^\s*effect\s*=\s*"([^"]+)"', statement)
            if effect and effect[1] != "Allow":
                continue
            action_list = re.search(r"(?s)\bactions\s*=\s*(\[.*?\])", statement)
            assert action_list, "Allow statement must declare an actions list"
            actions.update(json.loads(re.sub(r",\s*\]", "]", action_list[1])))
        return actions

    staging = (TERRAFORM_ROOT / "staging/iam.tf").read_text()
    bootstrap = (TERRAFORM_ROOT / "bootstrap/iam.tf").read_text()
    roles = {
        name for name, role in blocks(staging, "resource", "aws_iam_role").items()
        if re.search(
            r"(?m)^\s*permissions_boundary\s*=\s*local\.task_permissions_boundary_arn\s*$",
            role,
        )
    }
    assert roles, "No roles use the task permissions boundary"
    documents = blocks(staging, "data", "aws_iam_policy_document")
    boundary = blocks(bootstrap, "data", "aws_iam_policy_document")["staging_task_boundary"]
    boundary_actions = allowed_actions(boundary)
    checked_policies = set()
    missing = []
    for name, policy in blocks(staging, "resource", "aws_iam_role_policy").items():
        role = re.search(r"\brole\s*=\s*aws_iam_role\.(\w+)\.(?:id|name)\b", policy)
        assert role, f"Cannot resolve role for {name}"
        if role[1] not in roles:
            continue
        document = re.search(r"\bpolicy\s*=\s*data\.aws_iam_policy_document\.(\w+)\.json\b", policy)
        assert document, f"Cannot resolve policy document for {name}"
        checked_policies.add(name)
        for action in sorted(allowed_actions(documents[document[1]])):
            if not any(fnmatchcase(action.lower(), pattern.lower()) for pattern in boundary_actions):
                missing.append(f"{role[1]} / {name}: {action}")
    assert checked_policies, "No task-role policies were checked"
    assert not missing, "Task-role actions missing from boundary:\n" + "\n".join(missing)


def test_staging_task_boundary_limits_keys_and_rds_master_secret():
    boundary = (TERRAFORM_ROOT / "bootstrap/iam.tf").read_text().split(
        'data "aws_iam_policy_document" "staging_task_boundary"', 1
    )[1].split('\nresource "aws_iam_policy"', 1)[0]
    statements = {
        re.search(r'sid\s*=\s*"([^"]+)"', part)[1]: part
        for part in boundary.split("\n  statement {")[1:]
        if re.search(r'sid\s*=\s*"([^"]+)"', part)
    }
    key = statements["UseStagingDataKey"]
    assert set(re.findall(r'"(kms:[A-Za-z]+)"', key)) == {
        "kms:Decrypt", "kms:DescribeKey", "kms:Encrypt", "kms:GenerateDataKey",
    }
    assert re.findall(r'variable\s*=\s*"([^"]+)"', key) == [
        "aws:ResourceTag/project", "aws:ResourceTag/environment",
    ]
    for value in ("aiw", "staging"):
        _assert_hcl_assignment(key, "values", f'["{value}"]')
    via_service = statements["DecryptSecretsManagerKey"]
    assert set(re.findall(r'"(kms:[A-Za-z]+)"', via_service)) == {
        "kms:Decrypt", "kms:DescribeKey", "kms:ViaService",
    }
    _assert_hcl_assignment(via_service, "values", '["secretsmanager.${var.aws_region}.amazonaws.com"]')
    for statement in (key, via_service):
        _assert_hcl_assignment(statement, "resources", '["arn:aws:kms:${var.aws_region}:${var.aws_account_id}:key/*"]')
    regular = statements["ReadStagingSecrets"]
    assert "secret:aiw/staging/*" in regular
    assert "rds!db-" not in regular
    assert "condition {" not in regular
    master = statements["ReadRdsManagedMasterSecret"]
    _assert_hcl_assignment(master, "actions", '["secretsmanager:GetSecretValue"]')
    _assert_hcl_assignment(master, "resources", '["arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:rds!db-*"]')
    _assert_hcl_assignment(master, "variable", '"aws:ResourceTag/aws:rds:primaryDBInstanceArn"')
    _assert_hcl_assignment(master, "values", '["arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:aiw-staging-postgres"]')
