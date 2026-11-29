from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import aws_deploy_env_file
from scripts.render_aws_deploy_templates import (
    AwsTemplateRenderError,
    render_templates,
)
from test_aws_deploy_scaffold import _remove_env_value, _strict_env_file


@pytest.mark.parametrize("service", ["api", "worker"])
def test_runtime_task_requires_the_retired_accent(tmp_path, monkeypatch, service):
    env = _strict_env_file(tmp_path)
    key = "AIW_LEGACY_DOCUMENT_ACCENT"
    (task,) = render_templates(env_file=env, service_task_definitions_only=True, service_components=(service,))
    container = json.loads(task.rendered_text)["containerDefinitions"][0]
    assert {"name": key, "value": "legacy_red"} in container["environment"]

    monkeypatch.delenv(key, raising=False)
    _remove_env_value(env, key)
    with pytest.raises(AwsTemplateRenderError, match=f"missing {key}"):
        render_templates(env_file=env, service_task_definitions_only=True, service_components=(service,))


@pytest.mark.parametrize("aliases", [None, "", "{}", '{"stored-hr":"recovery-day-v3"}'])
def test_app_task_passes_wait_film_aliases_only_when_configured(tmp_path, monkeypatch, aliases):
    env = _strict_env_file(tmp_path)
    key = "AIW_WAIT_FILM_ALIASES"
    _remove_env_value(env, key)
    monkeypatch.delenv(key, raising=False)
    if aliases is not None:
        monkeypatch.setenv(key, aliases)
    monkeypatch.chdir(tmp_path)

    (task,) = render_templates(env_file=env, service_task_definitions_only=True, service_components=("app",))
    container = json.loads(task.rendered_text)["containerDefinitions"][0]
    entries = [entry["value"] for entry in container["environment"] if entry["name"] == key]
    assert entries == ([aliases] if aliases else [])


@pytest.mark.parametrize("aliases", ["not-json", "[]", '{"slug":1}', '{"":"film"}', '{"slug":""}'])
def test_app_task_rejects_invalid_wait_film_aliases(tmp_path, monkeypatch, aliases):
    env = _strict_env_file(tmp_path)
    key = "AIW_WAIT_FILM_ALIASES"
    _remove_env_value(env, key)
    monkeypatch.setenv(key, aliases)
    output = tmp_path / "rendered"

    with pytest.raises(AwsTemplateRenderError, match=key):
        render_templates(
            env_file=env,
            output_dir=output,
            service_task_definitions_only=True,
            service_components=("app",),
        )

    assert not output.exists()


def test_app_task_rejects_unknown_wait_film(tmp_path, monkeypatch):
    env = _strict_env_file(tmp_path)
    key = "AIW_WAIT_FILM_ALIASES"
    _remove_env_value(env, key)
    monkeypatch.setenv(key, '{"stored-hr":"not-a-film"}')
    output = tmp_path / "rendered"

    with pytest.raises(AwsTemplateRenderError, match=key) as error:
        render_templates(
            env_file=env,
            output_dir=output,
            service_task_definitions_only=True,
            service_components=("app",),
        )

    assert "not-a-film" in str(error.value)
    assert "recovery-day-v3" in str(error.value)
    assert not output.exists()


def test_app_task_requires_the_wait_film_folder_when_aliases_are_set(tmp_path, monkeypatch):
    env = _strict_env_file(tmp_path)
    key = "AIW_WAIT_FILM_ALIASES"
    _remove_env_value(env, key)
    monkeypatch.setenv(key, '{"stored-hr":"recovery-day-v3"}')
    missing = tmp_path / "wait-films"
    monkeypatch.setattr(aws_deploy_env_file, "WAIT_FILMS_DIR", missing)

    with pytest.raises(AwsTemplateRenderError, match=key) as error:
        render_templates(env_file=env, service_task_definitions_only=True, service_components=("app",))

    assert str(missing) in str(error.value)


def test_app_task_rejects_a_wait_film_alias_env_deviation(tmp_path, monkeypatch):
    env = _strict_env_file(tmp_path)
    key = "AIW_WAIT_FILM_ALIASES"
    _remove_env_value(env, key)
    monkeypatch.delenv(key, raising=False)
    deviation = {"service": "app", "action": "carry", "name": key, "value": '{"slug":"not-a-film"}'}
    env_values = aws_deploy_env_file.load_env_file(env)
    env_values["AIW_SERVICE_ENV_DEVIATIONS"] = json.dumps([deviation])
    aws_deploy_env_file.write_env_file(env, env_values)

    with pytest.raises(AwsTemplateRenderError, match=key):
        render_templates(env_file=env, service_task_definitions_only=True, service_components=("app",))


@pytest.mark.parametrize("action", ["carry", "drop"])
def test_api_render_refuses_to_carry_a_disabled_startup_probe(tmp_path, action):
    env = _strict_env_file(tmp_path)
    key = "AIW_SKIP_STARTUP_PROBE"
    values = aws_deploy_env_file.load_env_file(env)
    values["AIW_SERVICE_ENV_DEVIATIONS"] = json.dumps([
        {"service": "api", "action": action, "name": key, "value": "true"},
    ])
    aws_deploy_env_file.write_env_file(env, values)

    if action == "carry":
        with pytest.raises(AwsTemplateRenderError, match=key):
            render_templates(env_file=env, service_task_definitions_only=True, service_components=("api",))
    else:
        (task,) = render_templates(env_file=env, service_task_definitions_only=True, service_components=("api",))
        container = json.loads(task.rendered_text)["containerDefinitions"][0]
        assert all(item["name"] != key for item in container["environment"])


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_service_task_definition_render_selects_only_api_worker_and_app(tmp_path):
    deploy_dir = tmp_path / "deploy"
    for name in ("api", "worker", "app", "migrations"):
        _write_json(deploy_dir / "ecs/task-definitions" / f"{name}.json", {
            "containerDefinitions": [{"name": "otel-collector", "environment": []}],
        })
    _write_json(deploy_dir / "ecs/service-definitions/api-service.json", {})
    (deploy_dir / "otel").mkdir()
    (deploy_dir / "otel/collector.yaml").write_text("{}")
    env_file = tmp_path / "release.env"
    env_file.write_text(
        "\n".join(
            (
                "AIW_AWS_ACCOUNT_ID=210987654321",
                (
                    "AIW_SES_IDENTITY_ARN=arn:aws:ses:us-east-1:"
                    "210987654321:identity/mail.aiw.test"
                ),
                "AIW_EMAIL_PROVIDER=ses",
                "AIW_MODEL_PROVIDER=litellm",
            )
        ),
        encoding="utf-8",
    )

    rendered = render_templates(
        deploy_dir=deploy_dir,
        env_file=env_file,
        service_task_definitions_only=True,
    )

    assert [item.relative_path.as_posix() for item in rendered] == [
        "ecs/task-definitions/api.json",
        "ecs/task-definitions/app.json",
        "ecs/task-definitions/worker.json",
    ]


@pytest.mark.parametrize(
    ("components", "expected"),
    (
        (
            ("api", "worker"),
            [
                "ecs/task-definitions/api.json",
                "ecs/task-definitions/worker.json",
            ],
        ),
        (("app",), ["ecs/task-definitions/app.json"]),
    ),
)
def test_service_task_definition_render_selects_requested_components(
    tmp_path,
    components,
    expected,
):
    deploy_dir = tmp_path / "deploy"
    for name in ("api", "worker", "app", "migrations"):
        _write_json(deploy_dir / "ecs/task-definitions" / f"{name}.json", {
            "containerDefinitions": [{"name": "otel-collector", "environment": []}],
        })
    (deploy_dir / "otel").mkdir()
    (deploy_dir / "otel/collector.yaml").write_text("{}")
    env_file = tmp_path / "release.env"
    env_file.write_text(
        "\n".join(
            (
                "AIW_AWS_ACCOUNT_ID=210987654321",
                (
                    "AIW_SES_IDENTITY_ARN=arn:aws:ses:us-east-1:"
                    "210987654321:identity/mail.aiw.test"
                ),
                "AIW_EMAIL_PROVIDER=ses",
                "AIW_MODEL_PROVIDER=litellm",
            )
        ),
        encoding="utf-8",
    )

    rendered = render_templates(
        deploy_dir=deploy_dir,
        env_file=env_file,
        service_task_definitions_only=True,
        service_components=components,
    )

    assert [item.relative_path.as_posix() for item in rendered] == expected


def test_service_and_all_task_definition_modes_are_mutually_exclusive(tmp_path):
    env_file = tmp_path / "release.env"
    env_file.write_text("", encoding="utf-8")

    with pytest.raises(AwsTemplateRenderError, match="mutually exclusive"):
        render_templates(
            deploy_dir=tmp_path,
            env_file=env_file,
            task_definitions_only=True,
            service_task_definitions_only=True,
        )
