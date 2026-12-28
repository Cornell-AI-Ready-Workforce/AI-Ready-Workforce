"""The API gets its own task role only when a release turns single sign-on on."""

import json
import re

import pytest

from scripts.aws_deploy_env_file import AwsServiceReleaseEnvError, AwsTemplateRenderError
from scripts.derive_aws_service_release_env import write_env_file
from scripts.render_aws_deploy_templates import render_templates
from test_aws_deploy_scaffold import TERRAFORM_ROOT, _strict_env_file
from test_aws_service_release_env import (
    ACCOUNT_ID,
    RUNTIME_TASK_ROLE,
    _derive,
    _task_definition_files,
    _task_document,
    _write_task_document,
)
from deploy_test_env import DEPLOY_VALUES, replace_env_value

API_TASK_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/aiw-staging-api-task"
SSO_SECRETS = "secret:aiw/sso/*"


@pytest.fixture(autouse=True)
def _release_settings(monkeypatch):
    monkeypatch.delenv("AIW_SSO_ENABLED", raising=False)
    for name, value in DEPLOY_VALUES.items():
        monkeypatch.setenv(name, value)


def _set_role(path, role):
    document = _task_document(path)
    document["taskDefinition"]["taskRoleArn"] = role
    _write_task_document(path, document)


def _rendered(tmp_path, values):
    env_file = tmp_path / "release.env"
    write_env_file(env_file, values)
    tasks = {
        item.relative_path.stem: json.loads(item.rendered_text)
        for item in render_templates(env_file=env_file, service_task_definitions_only=True)
    }
    setting = {
        entry["name"]: entry["value"] for entry in tasks["api"]["containerDefinitions"][0]["environment"]
    }["AIW_SSO_ENABLED"]
    return tasks["api"]["taskRoleArn"], tasks["worker"]["taskRoleArn"], setting


@pytest.mark.parametrize("setting", [None, "", "false"])
def test_a_normal_release_does_not_need_the_new_role(tmp_path, monkeypatch, setting):
    if setting is not None:
        monkeypatch.setenv("AIW_SSO_ENABLED", setting)
    values = _derive(_task_definition_files(tmp_path))
    assert _rendered(tmp_path, values) == (RUNTIME_TASK_ROLE, RUNTIME_TASK_ROLE, "false")


def test_a_release_with_the_setting_on_moves_only_the_api(tmp_path, monkeypatch):
    monkeypatch.setenv("AIW_SSO_ENABLED", "true")
    values = _derive(_task_definition_files(tmp_path))
    assert _rendered(tmp_path, values) == (API_TASK_ROLE, RUNTIME_TASK_ROLE, "true")


def test_the_next_release_keeps_the_api_role_and_turns_the_setting_off(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    document["taskDefinition"]["taskRoleArn"] = API_TASK_ROLE
    document["taskDefinition"]["containerDefinitions"][0]["environment"].append(
        {"name": "AIW_SSO_ENABLED", "value": "true"}
    )
    _write_task_document(paths["api"], document)
    assert _rendered(tmp_path, _derive(paths)) == (API_TASK_ROLE, RUNTIME_TASK_ROLE, "false")


def test_a_worker_with_the_api_role_stops_the_release(tmp_path):
    paths = _task_definition_files(tmp_path)
    _set_role(paths["worker"], API_TASK_ROLE)
    with pytest.raises(AwsServiceReleaseEnvError, match="worker must use the staging runtime task role"):
        _derive(paths)


def test_an_unclear_setting_stops_the_release(tmp_path, monkeypatch):
    monkeypatch.setenv("AIW_SSO_ENABLED", "yes")
    with pytest.raises(AwsServiceReleaseEnvError, match="exactly true or false"):
        _derive(_task_definition_files(tmp_path))


@pytest.mark.parametrize(
    ("setting", "role", "message"),
    [
        ("True", API_TASK_ROLE, "exactly true or false"),
        ("true", RUNTIME_TASK_ROLE, "requires the API task role"),
    ],
)
def test_the_renderer_refuses_an_unsafe_setting(tmp_path, setting, role, message):
    env_file = _strict_env_file(tmp_path)
    replace_env_value(env_file, "AIW_SSO_ENABLED", setting)
    replace_env_value(env_file, "AIW_API_TASK_ROLE_ARN", role)
    with pytest.raises(AwsTemplateRenderError, match=message):
        render_templates(env_file=env_file, service_task_definitions_only=True)


@pytest.mark.parametrize("setting", ["true", "false"])
@pytest.mark.parametrize("components", [("api", "worker"), ("worker",)])
def test_the_renderer_never_gives_the_worker_the_api_role(tmp_path, setting, components):
    env_file = _strict_env_file(tmp_path)
    for name, value in (
        ("AIW_SSO_ENABLED", setting),
        ("AIW_API_TASK_ROLE_ARN", API_TASK_ROLE),
        ("AIW_ECS_TASK_ROLE_ARN", API_TASK_ROLE),
    ):
        replace_env_value(env_file, name, value)
    with pytest.raises(AwsTemplateRenderError, match="must be the worker role aiw-staging-runtime-task"):
        render_templates(
            env_file=env_file, service_task_definitions_only=True, service_components=components,
        )


def _block(text, header):
    return text.split(header, 1)[1].split("\n}\n", 1)[0]


def test_only_the_api_role_can_read_sso_secrets_and_only_while_the_setting_is_on():
    iam = (TERRAFORM_ROOT / "staging/iam.tf").read_text()
    boundary = _block(
        (TERRAFORM_ROOT / "bootstrap/iam.tf").read_text(),
        'data "aws_iam_policy_document" "staging_task_boundary" {',
    )
    assert iam.count(SSO_SECRETS) == 1
    assert SSO_SECRETS in _block(iam, 'data "aws_iam_policy_document" "api_task_sso" {')
    assert re.findall(r'aws_iam_policy_document\.api_task_sso\.json', iam) == ["aws_iam_policy_document.api_task_sso.json"]
    policy = _block(iam, 'resource "aws_iam_role_policy" "api_task_sso" {')
    assert "count = var.sso_enabled ? 1 : 0" in policy
    assert "aws_iam_role.api_task.id" in policy

    assert boundary.count(SSO_SECRETS) == 1
    gated = boundary.split('dynamic "statement" {', 1)[1].split("\n  }\n", 1)[0]
    assert "for_each = var.sso_enabled ? [1] : []" in gated and SSO_SECRETS in gated
    for root in ("bootstrap", "staging"):
        variable = _block((TERRAFORM_ROOT / root / "variables.tf").read_text(), 'variable "sso_enabled" {')
        assert re.search(r"default\s+= false", variable)


def test_release_and_deployment_roles_can_pass_the_api_role():
    for name in ("deployment-security", "github-actions", "workload-operator"):
        assert "role/aiw-staging-api-task" in (TERRAFORM_ROOT / f"bootstrap/{name}.tf").read_text()
