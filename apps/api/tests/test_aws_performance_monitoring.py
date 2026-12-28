import json
import re

import pytest
import yaml

from app.core.telemetry import _JOB_TYPES

from deploy_test_env import fake_deploy_values as fake_deploy_values

from test_aws_deploy_scaffold import AWS_DEPLOY, TASK_DEFINITIONS, _env, _rendered_json
from test_aws_service_release_env import (
    _derive,
    _primary_container,
    _task_definition_files,
    _task_document,
    _write_task_document,
)
from scripts.derive_aws_service_release_env import write_env_file
from scripts.render_aws_deploy_templates import render_templates

def test_rendered_services_export_through_a_local_nonessential_collector():
    rendered = render_templates(
        deploy_dir=AWS_DEPLOY, env_file=AWS_DEPLOY / ".env.example",
        allow_placeholder_values=True, service_task_definitions_only=True,
    )
    for service in ("api", "app", "worker"):
        task = _rendered_json(rendered, f"ecs/task-definitions/{service}.json")
        application, collector = task["containerDefinitions"]
        assert _env(application)["AIW_TELEMETRY_ENABLED"] == "true"
        assert _env(application)["AIW_RUNTIME_ENV"] == "production"
        assert _env(application)["AIW_TELEMETRY_OTLP_ENDPOINT"] == "http://127.0.0.1:4318"
        assert application["dependsOn"] == [{"containerName": "otel-collector", "condition": "START"}]
        assert collector["name"] == "otel-collector"
        assert not collector["essential"]
        assert "@sha256:" in collector["image"]
        assert not collector.get("secrets") and not collector.get("portMappings")
        config = yaml.safe_load(_env(collector)["AOT_CONFIG_CONTENT"])
        assert config["receivers"]["otlp"]["protocols"]["http"]["endpoint"] == "127.0.0.1:4318"
        assert set(config["service"]["pipelines"]) == {"traces", "metrics"}
        assert config["exporters"]["awsemf"]["output_destination"] == "stdout"
        assert config["exporters"]["awsemf"]["dimension_rollup_option"] == "NoDimensionRollup"
        declarations = config["exporters"]["awsemf"]["metric_declarations"]
        query_count = next(item for item in declarations if item["metric_name_selectors"] == ["^aiw.db.queries_per_request$"])
        assert query_count["dimensions"] == [["service.name", "http.route", "http.request.method", "outcome"]]
        assert collector["logConfiguration"]["options"]["awslogs-group"] == "/aiw/staging/telemetry"


def test_collector_publishes_job_type_series_for_every_job_type_except_the_scheduled_ones():
    config = yaml.safe_load((AWS_DEPLOY / "otel" / "collector.yaml").read_text())
    [declaration] = [
        item for item in config["exporters"]["awsemf"]["metric_declarations"]
        if any("job.type" in dimensions for dimensions in item["dimensions"])
    ]
    assert declaration["dimensions"] == [["service.name", "operation", "job.type", "outcome"]]
    [matcher] = declaration["label_matchers"]
    assert matcher["label_names"] == ["job.type"]
    published = {job_type for job_type in _JOB_TYPES | {"other"} if re.search(matcher["regex"], job_type)}
    assert (_JOB_TYPES | {"other"}) - published == {"assessment_autorevoke", "session_timebox_sweep"}


def test_aws_templates_render_with_example_env_contract(tmp_path):
    output_dir = tmp_path / "rendered"

    rendered = render_templates(
        deploy_dir=AWS_DEPLOY,
        env_file=AWS_DEPLOY / ".env.example",
        output_dir=output_dir,
        allow_placeholder_values=True,
    )

    assert {item.relative_path for item in rendered} == {
        path.relative_to(AWS_DEPLOY)
        for path in AWS_DEPLOY.rglob("*.json")
    }
    for item in rendered:
        assert "${" not in item.rendered_text
        assert json.loads(item.rendered_text)
        assert (output_dir / item.relative_path).exists()

    for task_path in TASK_DEFINITIONS.glob("*.json"):
        task = _rendered_json(rendered, f"ecs/task-definitions/{task_path.name}")
        if task_path.stem in {"api", "worker"}:
            assert _env(task["containerDefinitions"][0])["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
        for container in task["containerDefinitions"]:
            if container["name"] == "worker":
                assert container["linuxParameters"]["initProcessEnabled"] is True
            if task_path.stem in {"api", "app", "worker"}:
                assert container["stopTimeout"] == (60 if container["name"] == "app" else 120)
            else:
                assert "stopTimeout" not in container


@pytest.mark.usefixtures("fake_deploy_values")
def test_release_env_accepts_prior_tasks_that_carry_the_rendered_template_names(tmp_path, monkeypatch):
    monkeypatch.setenv("AIW_WAIT_FILM_ALIASES", '{"stored-hr":"recovery-day-v3"}')
    paths = _task_definition_files(tmp_path)
    output = tmp_path / "release.env"
    write_env_file(output, _derive(paths))
    for item in render_templates(env_file=output, service_task_definitions_only=True):
        service = item.relative_path.stem
        document = _task_document(paths[service])
        rendered = json.loads(item.rendered_text)["containerDefinitions"][0]
        _primary_container(document, service)["environment"] = rendered["environment"]
        _write_task_document(paths[service], document)

    values = _derive(paths)

    assert {"AIW_LEGACY_DOCUMENT_ACCENT", "AIW_WAIT_FILM_ALIASES"}.isdisjoint(values)
    assert {"AIW_TELEMETRY_ENABLED", "AIW_TELEMETRY_OTLP_ENDPOINT", "AIW_RUNTIME_ENV"}.isdisjoint(values)
