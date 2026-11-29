from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.derive_aws_service_release_env import (
    AwsServiceReleaseEnvError,
    derive_service_release_env,
    main,
    write_env_file,
)
from scripts.render_aws_deploy_templates import (
    AwsTemplateRenderError,
    load_env_file,
    render_templates,
)

from deploy_test_env import (
    ACCOUNT_ID,
    REGION,
    _runtime_environment,
    _runtime_secrets,
    _secret,
)
from deploy_test_env import fake_deploy_values as fake_deploy_values

pytestmark = pytest.mark.usefixtures("fake_deploy_values")


ROOT = Path(__file__).resolve().parents[3]
GIT_SHA = "0123456789abcdef0123456789abcdef01234567"
BUILD_ID = "987654321-2"
EXECUTION_ROLE = (
    f"arn:aws:iam::{ACCOUNT_ID}:role/aiw-staging-runtime-execution"
)
RUNTIME_TASK_ROLE = (
    f"arn:aws:iam::{ACCOUNT_ID}:role/aiw-staging-runtime-task"
)
APP_TASK_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/aiw-staging-app-task"
SES_IDENTITY_ARN = (
    f"arn:aws:ses:{REGION}:{ACCOUNT_ID}:identity/mail.aiw.test"
)


def _write_task_definition(
    path: Path,
    *,
    family: str,
    container_name: str,
    image: str,
    task_role: str,
    environment: dict[str, str],
    secrets: dict[str, str],
    log_group: str,
) -> None:
    task_definition = {
        "taskDefinitionArn": (
            f"arn:aws:ecs:{REGION}:{ACCOUNT_ID}:"
            f"task-definition/{family}:17"
        ),
        "family": family,
        "revision": 17,
        "status": "ACTIVE",
        "executionRoleArn": EXECUTION_ROLE,
        "taskRoleArn": task_role,
        "containerDefinitions": [
            {
                "name": container_name,
                "image": image,
                "environment": [
                    {"name": name, "value": value}
                    for name, value in environment.items()
                ],
                "secrets": [
                    {"name": name, "valueFrom": value}
                    for name, value in secrets.items()
                ],
                "logConfiguration": {
                    "logDriver": "awslogs",
                    "options": {
                        "awslogs-group": log_group,
                        "awslogs-region": REGION,
                        "awslogs-stream-prefix": container_name,
                    },
                },
            }
        ],
    }
    path.write_text(
        json.dumps({"taskDefinition": task_definition}),
        encoding="utf-8",
    )


def _task_definition_files(tmp_path: Path) -> dict[str, Path]:
    api_environment = _runtime_environment("aiw-api")
    api_environment.update(
        {
            "AIW_RAW_CONTENT_RETENTION_FLOOR": "2099-12-31",
            "AIW_TRUSTED_PROXY_HOPS": "1",
        }
    )
    worker_environment = _runtime_environment("aiw-worker")
    worker_environment["AIW_CLOUDWATCH_METRICS_ENABLED"] = "true"
    app_environment = {
        "NODE_ENV": "production",
        "HOSTNAME": "0.0.0.0",
        "AIW_API_BASE_URL": "https://api.aiw.test",
        "AIW_APP_BASE_DOMAIN": "app.aiw.test",
        "AIW_APP_BASE_URL": "https://app.aiw.test",
        "NEXT_PUBLIC_AIW_APP_BASE_URL": "https://app.aiw.test",
        "AIW_BUILD_ID": "previous-build",
        "AIW_GIT_SHA": "previous-release",
    }
    paths = {
        name: tmp_path / f"current-{name}.json"
        for name in ("api", "worker", "app")
    }
    _write_task_definition(
        paths["api"],
        family="aiw-dedicated-api",
        container_name="api",
        image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            "aiw-api:previous"
        ),
        task_role=RUNTIME_TASK_ROLE,
        environment=api_environment,
        secrets=_runtime_secrets(api=True),
        log_group="/aiw/staging/api",
    )
    _write_task_definition(
        paths["worker"],
        family="aiw-dedicated-worker",
        container_name="worker",
        image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            "aiw-api:previous"
        ),
        task_role=RUNTIME_TASK_ROLE,
        environment=worker_environment,
        secrets=_runtime_secrets(api=False),
        log_group="/aiw/staging/worker",
    )
    _write_task_definition(
        paths["app"],
        family="aiw-dedicated-app",
        container_name="app",
        image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            "aiw-app:previous"
        ),
        task_role=APP_TASK_ROLE,
        environment=app_environment,
        secrets={
            "AIW_SESSION_BINDING_SECRET": _secret(
                "session-binding-secret"
            )
        },
        log_group="/aiw/staging/app",
    )
    return paths


def _task_document(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_task_document(path: Path, document: dict) -> None:
    path.write_text(json.dumps(document), encoding="utf-8")


def _primary_container(document: dict, name: str) -> dict:
    return next(
        item
        for item in document["taskDefinition"]["containerDefinitions"]
        if item["name"] == name
    )


def _derive(
    paths: dict[str, Path], *, release_tag: str = "", env_deviations: Path | None = None,
) -> dict[str, str]:
    return derive_service_release_env(
        api_task_definition=paths["api"],
        worker_task_definition=paths["worker"],
        app_task_definition=paths["app"],
        aws_account_id=ACCOUNT_ID,
        aws_region=REGION,
        api_image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            f"aiw-api:{GIT_SHA}"
        ),
        app_image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            f"aiw-app:{GIT_SHA}"
        ),
        git_sha=GIT_SHA,
        build_id=BUILD_ID,
        ses_identity_arn=SES_IDENTITY_ARN,
        release_tag=release_tag,
        env_deviations=env_deviations,
    )


def test_release_env_rejects_multiple_release_tags(tmp_path):
    with pytest.raises(AwsServiceReleaseEnvError, match="multiple.*release tags"):
        _derive(_task_definition_files(tmp_path), release_tag="v0.8.1\nv0.8.2")


def test_renderer_rejects_placeholder_release_tag_and_empty_build_id(tmp_path):
    values = _derive(_task_definition_files(tmp_path))
    output = tmp_path / "release.env"
    values["AIW_RELEASE_TAG"] = "replace-with-release-tag"
    write_env_file(output, values)
    with pytest.raises(AwsTemplateRenderError, match="placeholder value for AIW_RELEASE_TAG"):
        render_templates(env_file=output, service_task_definitions_only=True)
    values["AIW_RELEASE_TAG"] = ""
    values["AIW_BUILD_ID"] = ""
    write_env_file(output, values)
    with pytest.raises(AwsTemplateRenderError, match="missing AIW_BUILD_ID"):
        render_templates(env_file=output, service_task_definitions_only=True)


def test_inherited_display_name_cannot_replace_service_commands(tmp_path):
    paths = _task_definition_files(tmp_path)
    display_name = (
        'x"}], "command": ["sh", "-c", "id"], "environment": '
        '[{"name": "AIW_DEDICATED_TENANT_DISPLAY_NAME", "value": "x'
    )
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        environment = _primary_container(document, service)["environment"]
        next(
            item
            for item in environment
            if item["name"] == "AIW_DEDICATED_TENANT_DISPLAY_NAME"
        )["value"] = display_name
        _write_task_document(paths[service], document)
    output = tmp_path / "release.env"
    write_env_file(output, _derive(paths))

    rendered = render_templates(
        env_file=output,
        service_task_definitions_only=True,
    )

    for item in rendered:
        service = item.relative_path.stem
        if service not in {"api", "worker"}:
            continue
        source = json.loads(item.source_path.read_text(encoding="utf-8"))
        expected_command = _primary_container(
            {"taskDefinition": source},
            service,
        )["command"]
        task = json.loads(item.rendered_text)
        container = _primary_container(
            {"taskDefinition": task},
            service,
        )
        environment = {
            entry["name"]: entry["value"]
            for entry in container["environment"]
        }
        assert container["command"] == expected_command
        assert environment["AIW_DEDICATED_TENANT_DISPLAY_NAME"] == display_name


def test_service_release_rejects_sender_outside_preserved_ses_identity(
    tmp_path,
):
    paths = _task_definition_files(tmp_path)
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        environment = _primary_container(document, service)["environment"]
        next(
            item
            for item in environment
            if item["name"] == "AIW_EMAIL_FROM"
        )["value"] = "invites@other.aiw.test"
        _write_task_document(paths[service], document)
    values = derive_service_release_env(
        api_task_definition=paths["api"],
        worker_task_definition=paths["worker"],
        app_task_definition=paths["app"],
        aws_account_id=ACCOUNT_ID,
        aws_region=REGION,
        api_image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            f"aiw-api:{GIT_SHA}"
        ),
        app_image=(
            f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/"
            f"aiw-app:{GIT_SHA}"
        ),
        git_sha=GIT_SHA,
        build_id=BUILD_ID,
        ses_identity_arn=SES_IDENTITY_ARN,
    )
    output = tmp_path / "release.env"
    write_env_file(output, values)

    with pytest.raises(
        AwsTemplateRenderError,
        match=(
            "AIW_EMAIL_FROM domain must match "
            "AIW_SES_IDENTITY_ARN domain"
        ),
    ):
        render_templates(
            env_file=output,
            service_task_definitions_only=True,
        )


@pytest.mark.parametrize("release_tag", [None, "v0.8.1"])
def test_release_env_derives_live_nonsecret_config_and_overrides_release(
    tmp_path,
    capsys,
    release_tag,
):
    paths = _task_definition_files(tmp_path)
    output = tmp_path / "release.env"
    api_image = (
        f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/aiw-api:{GIT_SHA}"
    )
    app_image = (
        f"{ACCOUNT_ID}.dkr.ecr.{REGION}.amazonaws.com/aiw-app:{GIT_SHA}"
    )

    exit_code = main(
        [
            "--api-task-definition",
            str(paths["api"]),
            "--worker-task-definition",
            str(paths["worker"]),
            "--app-task-definition",
            str(paths["app"]),
            "--aws-account-id",
            ACCOUNT_ID,
            "--aws-region",
            REGION,
            "--api-image",
            api_image,
            "--app-image",
            app_image,
            "--git-sha",
            GIT_SHA,
            "--build-id",
            BUILD_ID,
            "--ses-identity-arn",
            SES_IDENTITY_ARN,
            "--output",
            str(output),
            *(["--release-tag", release_tag] if release_tag else []),
        ]
    )

    assert exit_code == 0
    assert capsys.readouterr().out.startswith("aws-service-release-env: OK ")
    values = load_env_file(output)
    assert values["AIW_API_IMAGE"] == api_image
    assert values["AIW_APP_IMAGE"] == app_image
    assert values["AIW_GIT_SHA"] == GIT_SHA
    assert values["AIW_BUILD_ID"] == BUILD_ID
    assert values["AIW_RELEASE_TAG"] == (release_tag or "")
    assert values["AIW_SES_IDENTITY_ARN"] == SES_IDENTITY_ARN
    assert values["AIW_ECS_EXECUTION_ROLE_ARN"] == EXECUTION_ROLE
    assert values["AIW_DATABASE_URL_SECRET_ARN"] == _secret(
        "database-url"
    )
    assert values["AIW_PLATFORM_OPERATOR_EMAILS_SECRET_ARN"] == _secret(
        "platform-operator-emails"
    )
    assert values["AIW_PLATFORM_OPERATOR_PASSWORD_SECRET_ARN"] == _secret(
        "platform-operator-password"
    )
    assert list(values) == sorted(values)
    assert not any("previous" in value for value in values.values())
    assert not any("TASK_DEFINITION_ARN" in name for name in values)
    assert all(
        value.startswith("arn:aws:secretsmanager:")
        for name, value in values.items()
        if "SECRET" in name
    )

    rendered = render_templates(
        env_file=output,
        output_dir=tmp_path / "rendered",
        service_task_definitions_only=True,
    )
    assert {item.relative_path.name for item in rendered} == {
        "api.json",
        "worker.json",
        "app.json",
    }
    for item in rendered:
        task = json.loads(item.rendered_text)
        container_name = item.relative_path.stem
        container = next(
            value
            for value in task["containerDefinitions"]
            if value["name"] == container_name
        )
        environment = {
            value["name"]: value["value"]
            for value in container["environment"]
        }
        assert environment["AIW_GIT_SHA"] == GIT_SHA
        assert environment["AIW_BUILD_ID"] == BUILD_ID
        assert environment["AIW_RELEASE_TAG"] == (release_tag or "")


def test_release_env_tolerates_study_entry_environment_on_api_only(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    _primary_container(document, "api")["environment"].extend(
        [
            {"name": "AIW_STUDY_ENTRY_TENANT_ID", "value": "org_aiw-demo"},
            {"name": "AIW_STUDY_ENTRY_RUN_ID", "value": ""},
            {"name": "AIW_OPEN_ENTRY_ORG_SLUG", "value": "tryout"},
            {
                "name": "AIW_STUDY_COMPLETION_REDIRECT_URL",
                "value": "https://connect.example.test/complete",
            },
            {"name": "AIW_STUDY_COMPLETION_CODE", "value": "CODE1234"},
        ]
    )
    _write_task_document(paths["api"], document)

    values = _derive(paths)

    assert "AIW_STUDY_ENTRY_TENANT_ID" not in values
    assert "AIW_STUDY_ENTRY_RUN_ID" not in values
    assert "AIW_OPEN_ENTRY_ORG_SLUG" not in values


@pytest.mark.parametrize(
    "name",
    ["AIW_STUDY_ENTRY_RUN_ID", "AIW_OPEN_ENTRY_ORG_SLUG"],
)
def test_release_env_rejects_study_entry_environment_on_worker(tmp_path, name):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    _primary_container(document, "worker")["environment"].append(
        {"name": name, "value": ""}
    )
    _write_task_document(paths["worker"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=f"worker environment contains unexpected {name}",
    ):
        _derive(paths)


@pytest.mark.parametrize("prior_value", ["False"])
def test_release_env_keeps_litellm_cost_map_template_owned(tmp_path, prior_value):
    paths = _task_definition_files(tmp_path)
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        _primary_container(document, service)["environment"].append(
            {"name": "LITELLM_LOCAL_MODEL_COST_MAP", "value": prior_value}
        )
        _write_task_document(paths[service], document)

    values = _derive(paths)

    assert "LITELLM_LOCAL_MODEL_COST_MAP" not in values
    output = tmp_path / "release.env"
    write_env_file(output, values)
    rendered = render_templates(
        env_file=output,
        service_task_definitions_only=True,
        service_components=("api", "worker"),
    )
    assert {item.relative_path.stem for item in rendered} == {"api", "worker"}
    for item in rendered:
        container = _primary_container(
            {"taskDefinition": json.loads(item.rendered_text)},
            item.relative_path.stem,
        )
        environment = {entry["name"]: entry["value"] for entry in container["environment"]}
        assert environment["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"


@pytest.mark.parametrize(
    ("name", "value"),
    [("AIW_WORKER_CONCURRENCY", "8"), ("LITELLM_LOCAL_MODEL_COST_MAP", "True")],
)
def test_release_env_rejects_runtime_template_environment_on_app(tmp_path, name, value):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["app"])
    _primary_container(document, "app")["environment"].append(
        {"name": name, "value": value}
    )
    _write_task_document(paths["app"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=f"app environment contains unexpected {name}",
    ):
        _derive(paths)


def test_release_env_rejects_worker_template_environment_on_api(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    _primary_container(document, "api")["environment"].append(
        {"name": "AIW_WORKER_CONCURRENCY", "value": "8"}
    )
    _write_task_document(paths["api"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="api environment contains unexpected AIW_WORKER_CONCURRENCY",
    ):
        _derive(paths)


def test_release_env_rejects_unexpected_direct_environment_values(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    _primary_container(document, "api")["environment"].append(
        {"name": "DATABASE_PASSWORD", "value": "must-not-be-copied"}
    )
    _write_task_document(paths["api"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="api environment contains unexpected DATABASE_PASSWORD.*--env-deviations.*AIW_FAST_LANE_ENV_DEVIATIONS",
    ):
        _derive(paths)


@pytest.mark.parametrize(
    ("declarations", "error"),
    [
        ([{"service": "api", "name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "action": "drop"}], "not present"),
        ([{"service": "worker", "name": "AIW_DEPLOY_TIER", "action": "drop"}], "contract-owned"),
        ([{"service": "worker", "name": "AIW_WORKER_CONCURRENCY", "action": "carry"}], "contract-owned"),
        ([{"service": "worker", "name": "AIW_GIT_SHA", "action": "drop"}], "contract-owned"),
        ([{"service": "worker", "name": "AIW_DATABASE_URL", "action": "carry"}], "secret"),
        ([{"service": "invalid", "name": "EXTRA", "action": "carry"}], "service"),
        ([{"service": "worker", "name": "EXTRA", "action": "ignore"}], "action"),
        ([{"service": "worker", "name": "EXTRA\nNAME", "action": "carry"}], "name"),
        ([{"service": "worker", "name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "action": action}
          for action in ("carry", "drop")], "duplicate"),
        ({"worker": "carry"}, "list"),
        ([{"service": "worker", "name": "EXTRA", "action": "carry", "value": "replacement"}], "action only"),
    ],

    ids=[
        'declarations1-not present',
        'declarations2-contract-owned',
        'declarations3-contract-owned',
        'declarations4-contract-owned',
        'declarations5-secret',
        'declarations6-service',
        'declarations7-action',
        'declarations8-name',
        'declarations9-duplicate',
        'declarations10-list',
        'declarations11-action only',
    ],
)
def test_release_env_rejects_invalid_deviation_declarations(tmp_path, declarations, error):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    _primary_container(document, "worker")["environment"].append(
        {"name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "value": "180000"}
    )
    _write_task_document(paths["worker"], document)
    deviations = tmp_path / "deviations.json"
    deviations.write_text(json.dumps(declarations))
    with pytest.raises(AwsServiceReleaseEnvError, match=error):
        _derive(paths, env_deviations=deviations)


@pytest.mark.parametrize("content", [None, "invalid JSON"])
def test_release_env_rejects_unreadable_deviation_file(tmp_path, content):
    deviations = tmp_path / "deviations.json"
    if content is not None:
        deviations.write_text(content)
    with pytest.raises(AwsServiceReleaseEnvError, match="cannot read --env-deviations"):
        _derive(_task_definition_files(tmp_path), env_deviations=deviations)


def test_release_env_declaration_does_not_allow_other_extra_names(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    _primary_container(document, "worker")["environment"].extend([
        {"name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "value": "180000"},
        {"name": "AIW_UNDECLARED_EXTRA", "value": "not approved"},
    ])
    _write_task_document(paths["worker"], document)
    deviations = tmp_path / "deviations.json"
    deviations.write_text(json.dumps([
        {"service": "worker", "name": "AIW_DATABASE_STATEMENT_TIMEOUT_MS", "action": "carry"},
    ]))
    with pytest.raises(AwsServiceReleaseEnvError, match="unexpected AIW_UNDECLARED_EXTRA.*--env-deviations"):
        _derive(paths, env_deviations=deviations)


def test_release_env_rejects_task_definition_account_mismatch(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    document["taskDefinition"]["taskDefinitionArn"] = document[
        "taskDefinition"
    ]["taskDefinitionArn"].replace(ACCOUNT_ID, "999999999999")
    _write_task_document(paths["api"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="taskDefinitionArn must match account, region, and family",
    ):
        _derive(paths)


def test_release_env_rejects_wrong_family(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    document["taskDefinition"]["family"] = "aiw-dedicated-api"
    _write_task_document(paths["worker"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="worker family must be exactly aiw-dedicated-worker",
    ):
        _derive(paths)


def test_release_env_rejects_wrong_role(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["app"])
    document["taskDefinition"]["taskRoleArn"] = RUNTIME_TASK_ROLE
    _write_task_document(paths["app"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="app task role must be the exact staging app task role",
    ):
        _derive(paths)


def test_release_env_rejects_runtime_region_drift(tmp_path):
    paths = _task_definition_files(tmp_path)
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        environment = _primary_container(document, service)["environment"]
        next(
            item
            for item in environment
            if item["name"] == "AIW_MANAGED_SECRETS_REGION"
        )["value"] = "us-west-2"
        _write_task_document(paths[service], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=(
            "api environment AIW_MANAGED_SECRETS_REGION "
            "must be exactly us-east-1"
        ),
    ):
        _derive(paths)


def test_release_env_rejects_mismatched_runtime_environment(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    environment = _primary_container(document, "worker")["environment"]
    next(
        item
        for item in environment
        if item["name"] == "AIW_DEDICATED_TENANT_SLUG"
    )["value"] = "other-tenant"
    _write_task_document(paths["worker"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=(
            "api and worker environment AIW_DEDICATED_TENANT_SLUG must match"
        ),
    ):
        _derive(paths)


def test_release_env_rejects_secret_arn_account_mismatch(tmp_path):
    paths = _task_definition_files(tmp_path)
    wrong_arn = _secret("database-url").replace(
        ACCOUNT_ID,
        "999999999999",
    )
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        secrets = _primary_container(document, service)["secrets"]
        next(item for item in secrets if item["name"] == "AIW_DATABASE_URL")[
            "valueFrom"
        ] = wrong_arn
        _write_task_document(paths[service], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=(
            "AIW_DATABASE_URL must be the expected staging "
            "Secrets Manager ARN"
        ),
    ):
        _derive(paths)


def test_release_env_rejects_unexpected_secret_references(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["worker"])
    _primary_container(document, "worker")["secrets"].append(
        {"name": "UNEXPECTED_SECRET", "valueFrom": _secret("unexpected")}
    )
    _write_task_document(paths["worker"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="worker secrets contains unexpected UNEXPECTED_SECRET",
    ):
        _derive(paths)


def test_release_env_rejects_empty_required_environment_values(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["app"])
    environment = _primary_container(document, "app")["environment"]
    next(
        item for item in environment if item["name"] == "AIW_API_BASE_URL"
    )["value"] = ""
    _write_task_document(paths["app"], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match="app environment AIW_API_BASE_URL must be nonempty",
    ):
        _derive(paths)


def test_release_env_rejects_a_different_secret_with_shared_name_prefix(
    tmp_path,
):
    paths = _task_definition_files(tmp_path)
    for service in ("api", "worker"):
        document = _task_document(paths[service])
        secrets = _primary_container(document, service)["secrets"]
        next(item for item in secrets if item["name"] == "AIW_DATABASE_URL")[
            "valueFrom"
        ] = _secret("database-url-copy")
        _write_task_document(paths[service], document)

    with pytest.raises(
        AwsServiceReleaseEnvError,
        match=(
            "AIW_DATABASE_URL must be the expected staging "
            "Secrets Manager ARN"
        ),
    ):
        _derive(paths)
