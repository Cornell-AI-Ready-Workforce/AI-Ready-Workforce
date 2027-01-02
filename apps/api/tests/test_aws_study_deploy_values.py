import json
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.repositories.runtime import case_repository
from app.repositories.store import store
from app.services import assessment_runs_entry as run_entry
from deploy_test_env import DEPLOY_VALUES, fake_deploy_values as fake_deploy_values
from test_study_entry import study_entry_configured as study_entry_configured
from test_aws_service_release_env import (
    _derive, _primary_container, _task_definition_files, _task_document, _write_task_document,
)
from scripts.derive_aws_service_release_env import AwsServiceReleaseEnvError, write_env_file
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
    assert values["AIW_STUDY_SCORING_UNIT_SHA256"] == "a" * 64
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
    "AIW_STUDY_SCORING_UNIT_SHA256",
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


@pytest.mark.usefixtures("fake_deploy_values")
@pytest.mark.parametrize("key", ["AIW_STUDY_ENTRY_RUN_ID", "AIW_STUDY_ENTRY_TENANT_ID",
                                 "AIW_STUDY_SCORING_UNIT_SHA256"])
def test_release_refuses_stale_study_configuration(tmp_path, monkeypatch, key):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths["api"])
    _primary_container(document, "api")["environment"].extend(
        {"name": name, "value": value} for name, value in DEPLOY_VALUES.items() if name.startswith("AIW_STUDY_")
    )
    _write_task_document(paths["api"], document)
    monkeypatch.setenv(key, "b" * 64 if key.endswith("SHA256") else "stale")
    with pytest.raises(AwsServiceReleaseEnvError, match=f"live study differs: {key}"):
        _derive(paths)


def test_study_startup_checks_live_unit_without_creating_a_participant(study_entry_configured, monkeypatch):
    from aiw_scoring.engine_api import unit_sha256

    run = store.assessment_runs.get(UUID(study_entry_configured))
    family = case_repository.get_task_family(UUID(run["task_family_id"]))
    expected = unit_sha256(family.scoring_unit.model_dump(mode="json"))
    settings = get_settings()
    monkeypatch.setattr(settings, "study_scoring_unit_sha256", expected)
    run_entry.verify_study_scoring_unit()
    monkeypatch.setattr(settings, "study_scoring_unit_sha256", "b" * 64)
    with pytest.raises(RuntimeError, match="study_scoring_unit_mismatch"):
        run_entry.verify_study_scoring_unit()
    assert not list(store.assessment_participants.values())
