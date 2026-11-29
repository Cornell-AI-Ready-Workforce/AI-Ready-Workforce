import json

import pytest

from scripts.derive_aws_service_release_env import AwsServiceReleaseEnvError, write_env_file
from scripts.render_aws_deploy_templates import render_templates
from test_aws_service_release_env import (
    _derive,
    _primary_container,
    _task_definition_files,
    _task_document,
    _write_task_document,
)

from deploy_test_env import fake_deploy_values as fake_deploy_values

pytestmark = pytest.mark.usefixtures("fake_deploy_values")


RATE_LIMIT = "AIW_ASSESSMENT_PUBLIC_RATE_LIMIT"


@pytest.mark.parametrize("prior_value", [None, "60"])
def test_release_renders_the_template_rate_limit(tmp_path, prior_value):
    paths = _task_definition_files(tmp_path)
    prior = _task_document(paths["api"])
    environment = _primary_container(prior, "api")["environment"]
    assert all(entry["name"] != RATE_LIMIT for entry in environment)
    if prior_value is not None:
        environment.append({"name": RATE_LIMIT, "value": prior_value})
        _write_task_document(paths["api"], prior)

    values = _derive(paths)
    assert RATE_LIMIT not in values
    env_file = tmp_path / "release.env"
    write_env_file(env_file, values)
    (rendered_api,) = render_templates(
        env_file=env_file,
        service_task_definitions_only=True,
        service_components=("api",),
    )

    task = {"taskDefinition": json.loads(rendered_api.rendered_text)}
    assert [
        entry["value"]
        for entry in _primary_container(task, "api")["environment"]
        if entry["name"] == RATE_LIMIT
    ] == ["600"]


@pytest.mark.parametrize("service", ["worker", "app"])
def test_release_rejects_the_api_rate_limit_on_other_services(tmp_path, service):
    paths = _task_definition_files(tmp_path)
    prior = _task_document(paths[service])
    _primary_container(prior, service)["environment"].append({"name": RATE_LIMIT, "value": "600"})
    _write_task_document(paths[service], prior)

    with pytest.raises(AwsServiceReleaseEnvError, match=f"{service} environment contains unexpected {RATE_LIMIT}"):
        _derive(paths)
