import json

import pytest

from scripts.derive_aws_service_release_env import write_env_file
from scripts.render_aws_deploy_templates import (
    AwsTemplateRenderError,
    load_env_file,
    render_templates,
)
from test_aws_deploy_scaffold import AWS_DEPLOY, _strict_env_file


def test_api_render_uses_the_study_deploy_values(tmp_path):
    (api,) = render_templates(
        env_file=_strict_env_file(tmp_path),
        service_task_definitions_only=True,
        service_components=("api",),
    )

    container = json.loads(api.rendered_text)["containerDefinitions"][0]
    values = {entry["name"]: entry["value"] for entry in container["environment"]}
    assert values["AIW_OPEN_ENTRY_ORG_SLUG"] == "synthetic-tryout"
    assert values["AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"] == "operators.example.test"
    assert values["AIW_STUDY_ENTRY_RUN_ID"] == "11111111-2222-4333-8444-555555555555"
    assert values["AIW_STUDY_ENTRY_TENANT_ID"] == "org_synthetic-study"
    assert values["AIW_STUDY_COMPLETION_CODE"] == "F000000001"
    assert values["AIW_STUDY_COMPLETION_REDIRECT_URL"] == (
        "https://survey.example.test/jfe/form/SV_TEST_FIXTURE"
    )


@pytest.mark.parametrize("name", [
    "AIW_OPEN_ENTRY_ORG_SLUG",
    "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN",
    "AIW_STUDY_COMPLETION_CODE",
    "AIW_STUDY_COMPLETION_REDIRECT_URL",
    "AIW_STUDY_ENTRY_RUN_ID",
    "AIW_STUDY_ENTRY_TENANT_ID",
])
def test_api_render_requires_study_deploy_value(tmp_path, monkeypatch, name):
    env_file = _strict_env_file(tmp_path)
    monkeypatch.delenv(name, raising=False)
    env_file.write_text(
        "\n".join(line for line in env_file.read_text().splitlines() if not line.startswith(f"{name}="))
        + "\n"
    )

    with pytest.raises(AwsTemplateRenderError, match=f"missing {name}"):
        render_templates(
            env_file=env_file,
            service_task_definitions_only=True,
            service_components=("api",),
        )


def test_api_render_rejects_example_study_completion_values():
    with pytest.raises(AwsTemplateRenderError) as error:
        render_templates(
            env_file=AWS_DEPLOY / ".env.example",
            service_task_definitions_only=True,
            service_components=("api",),
        )

    assert "placeholder value for AIW_STUDY_COMPLETION_CODE" in str(error.value)
    assert "placeholder value for AIW_STUDY_COMPLETION_REDIRECT_URL" in str(error.value)


def test_renderer_env_file_round_trips_arbitrary_ecs_string_values(tmp_path):
    output = tmp_path / "release.env"
    expected = '  "AIW\\Demo"\nsecond line  '

    write_env_file(
        output,
        {"AIW_DEDICATED_TENANT_DISPLAY_NAME": expected},
    )

    assert load_env_file(output) == {
        "AIW_DEDICATED_TENANT_DISPLAY_NAME": expected
    }
