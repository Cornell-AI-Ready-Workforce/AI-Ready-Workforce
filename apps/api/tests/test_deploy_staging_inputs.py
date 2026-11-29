import os
import subprocess

import pytest

from test_deploy_staging_workflow import ROOT, SCHEMA_ACK_SCRIPT, _workflow


def test_release_derivation_uses_the_verified_staging_ses_identity() -> None:
    workflow = _workflow()
    deploy = workflow["jobs"]["deploy"]

    assert deploy["env"]["SES_IDENTITY_ARN"] == (
        "arn:aws:ses:us-east-1:${{ secrets.AWS_ACCOUNT_ID }}:"
        "identity/${{ vars.AIW_SES_IDENTITY_DOMAIN }}"
    )
    render = next(
        step
        for step in deploy["steps"]
        if step.get("name") == "Derive and render selected service task definitions"
    )["run"]
    assert '--ses-identity-arn "$SES_IDENTITY_ARN"' in render


REQUIRED_SETTINGS = {
    "AWS_ACCOUNT_ID": "123456789012",
    "AIW_SES_IDENTITY_DOMAIN": "mail.example.com",
    "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN": "example.com",
    "AIW_OPEN_ENTRY_ORG_SLUG": "example-org",
    "AIW_STUDY_ENTRY_RUN_ID": "example-run",
    "AIW_STUDY_ENTRY_TENANT_ID": "example-tenant",
    "AIW_STUDY_COMPLETION_REDIRECT_URL": "https://example.com/study",
    "AIW_STUDY_COMPLETION_CODE": "example-code",
    "AIW_LEGACY_DOCUMENT_ACCENT": "example-accent",
}
STUDY_SECRETS = {
    "AIW_STUDY_ENTRY_RUN_ID", "AIW_STUDY_ENTRY_TENANT_ID",
    "AIW_STUDY_COMPLETION_REDIRECT_URL", "AIW_STUDY_COMPLETION_CODE",
}


@pytest.mark.parametrize("missing", [None, *REQUIRED_SETTINGS])
def test_workflow_requires_staging_settings_before_building_images(missing):
    deploy = _workflow()["jobs"]["deploy"]
    named = {step.get("name"): step for step in deploy["steps"]}
    preflight = named["Require staging settings"]
    render = named["Derive and render selected service task definitions"]
    assert deploy["steps"].index(preflight) < deploy["steps"].index(named["Set up pinned Buildx"])
    assert deploy["env"]["AWS_ACCOUNT_ID"] == "${{ secrets.AWS_ACCOUNT_ID }}"
    for name in STUDY_SECRETS:
        assert preflight["env"][name] == render["env"][name] == "${{ secrets." + name + " }}"
        assert name not in deploy["env"]

    settings = REQUIRED_SETTINGS | ({missing: " "} if missing else {})
    result = subprocess.run(
        ["bash", "-c", preflight["run"]],
        env={**os.environ, **settings},
        cwd=ROOT, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == (1 if missing else 0), result.stderr
    if missing:
        assert missing in result.stderr
    for name in STUDY_SECRETS | {"AWS_ACCOUNT_ID"}:
        assert REQUIRED_SETTINGS[name] not in result.stdout + result.stderr


@pytest.mark.parametrize(("api_status", "app_status"), [(0, 0), (1, 0), (0, 2)])
def test_build_report_records_duration_only_when_both_images_build(tmp_path, api_status, app_status):
    build = next(
        step for step in _workflow()["jobs"]["deploy"]["steps"]
        if step.get("name") == "Build API and app images before AWS authentication"
    )
    assert build["run"] == "bash deploy/aws/build_workflow_release_images.sh"
    source_line = (ROOT / "deploy/aws/build_workflow_release_images.sh").read_text().strip().splitlines()[-1]
    assert source_line == "source deploy/aws/report_workflow_image_build.sh"
    for image in ("api", "app"):
        (tmp_path / f"{image}.log").write_text(f"{image} build output\n")
    github_env = tmp_path / "github.env"
    result = subprocess.run(
        ["bash", "-euc", "date() { echo 19; }; " + source_line],
        env={
            **os.environ, "api_status": str(api_status), "app_status": str(app_status),
            "api_log": str(tmp_path / "api.log"), "app_log": str(tmp_path / "app.log"),
            "GITHUB_ENV": str(github_env), "build_started_at": "7",
        },
        cwd=ROOT, capture_output=True, text=True, timeout=5,
    )
    assert "api build output" in result.stdout and "app build output" in result.stdout
    if api_status or app_status:
        assert result.returncode == 1
        assert f"image builds failed: api={api_status} app={app_status}" in result.stderr
        assert not github_env.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert github_env.read_text() == "BUILD_DURATION_SECONDS=12\n"


def test_registry_report_waits_for_both_images_and_redacts_account_id(tmp_path):
    steps = _workflow()["jobs"]["deploy"]["steps"]
    publish = next(step for step in steps if step.get("name") == "Publish or verify immutable images")
    report = publish["run"].strip().splitlines()[-1]
    account = REQUIRED_SETTINGS["AWS_ACCOUNT_ID"]
    for image in ("api", "app"):
        (tmp_path / f"{image}.log").write_text(f"{image} image in registry {account}\n")
    result = subprocess.run(
        ["bash", "-ec", '(exit 17) & api_pid=$!\n(exit 0) & app_pid=$!\n' + report],
        env={
            **os.environ, "AWS_ACCOUNT_ID": account,
            "api_log": str(tmp_path / "api.log"), "app_log": str(tmp_path / "app.log"),
        },
        cwd=ROOT, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 1
    assert "image publish failed: api=17 app=0" in result.stderr
    for image in ("api", "app"):
        assert f"{image} image in registry [redacted]" in result.stdout
    assert account not in result.stdout + result.stderr


@pytest.mark.parametrize("poll", ["poll_for_services", "wait_for_rollback_services"])
def test_workflow_rollout_hides_account_id_and_keeps_failure(poll):
    steps = _workflow()["jobs"]["deploy"]["steps"]
    rollout = next(step["run"] for step in steps
                   if step.get("name") == "Register deploy and verify selected service revisions")
    definitions = rollout[rollout.index("wait_for_rollback_services() {"):rollout.index("verify_service() (")]
    result = subprocess.run(
        ["bash", "-o", "pipefail", "-c", definitions + '''
wait_for_rollout() {
  echo "revision arn:aws:ecs:us-east-1:$AWS_ACCOUNT_ID:task-definition/aiw-dedicated-api:2"
  return 17
}
''' + poll + " aiw-dedicated-api"],
        env={
            **os.environ, "AWS_ACCOUNT_ID": REQUIRED_SETTINGS["AWS_ACCOUNT_ID"],
            "AWS_REGION": "us-east-1", "cluster": "staging",
            "prior_revisions": "prior", "new_revisions": "new",
        },
        cwd=ROOT, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 17
    assert "us-east-1:[redacted]:task-definition/aiw-dedicated-api:2" in result.stdout
    assert REQUIRED_SETTINGS["AWS_ACCOUNT_ID"] not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("changed", "ack", "success", "error"),
    [
        (True, "", False, "schema_ack"),
        (True, "release.sql", True, None),
        (True, "missing.sql", False, "bare filename"),
        (True, "../release.sql", False, "bare filename"),
        (False, "", True, None),
        (False, "release.sql", False, "no schema files changed"),
    ],
)
def test_schema_gate_requires_dispatch_ack_and_reports_changed_files(
    tmp_path, changed, ack, success, error
) -> None:
    schema = next(
        step for step in _workflow()["jobs"]["deploy"]["steps"]
        if step.get("name") == "Reject schema changes from deployed API commit"
    )
    assert schema["env"]["SCHEMA_ACK"] == "${{ inputs.schema_ack }}"
    one_shots = tmp_path / "deploy/aws/one-shots"
    one_shots.mkdir(parents=True)
    (one_shots / "release.sql").touch()
    (tmp_path / SCHEMA_ACK_SCRIPT).symlink_to(ROOT / SCHEMA_ACK_SCRIPT)
    result = subprocess.run(
        ["bash", "-c", r'''
git() {
  case "$*" in
    "merge-base --is-ancestor $DEPLOYED_API_SHA $RELEASE_SHA") return 0 ;;
    "diff --quiet $DEPLOYED_API_SHA $RELEASE_SHA -- apps/api/alembic apps/api/app/models")
      [[ "$CHANGED" == false ]] ;;
    "diff --name-only $DEPLOYED_API_SHA $RELEASE_SHA -- apps/api/alembic apps/api/app/models")
      printf '%s\n' apps/api/alembic/versions/new.py apps/api/app/models/new.py ;;
    *) echo "unexpected git command: $*" >&2; return 90 ;;
  esac
}
''' + schema["run"]],
        env={
            **os.environ, "DEPLOYED_API_SHA": "a" * 40, "RELEASE_SHA": "b" * 40,
            "REQUESTED_TAG": "v0.1.1",
            "SCHEMA_ACK": ack, "CHANGED": str(changed).lower(),
        },
        cwd=tmp_path, capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is success, result.stderr
    if error:
        assert error in result.stderr
    if ack == "missing.sql":
        assert "deploy/aws/one-shots/missing.sql" in result.stderr
        assert "dispatch again with the applied one-shot filename" in result.stderr
        assert "cannot be acknowledged from a hosted checkout" in result.stderr
    if changed and not ack:
        for expected in (
            "apps/api/alembic/versions/new.py", "apps/api/app/models/new.py",
            "one-shot", "workflow_dispatch", "schema_ack", "revision=v0.1.1",
        ):
            assert expected in result.stderr


def test_release_uses_deployed_revision_schema_guard_and_service_only_renderer() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]
    named = {
        step.get("name", step.get("uses")): (index, step)
        for index, step in enumerate(steps)
    }

    publish_index = named["Publish or verify immutable images"][0]
    scan_index = named["Require clean ECR scans for OCI arm64 images"][0]
    capture_index, capture = named["Capture deployed service revisions"]
    schema_index, schema = named["Reject schema changes from deployed API commit"]
    render_index, render = named["Derive and render selected service task definitions"]
    assert capture_index < schema_index < publish_index < scan_index < render_index

    assert capture["run"].strip() == "bash deploy/aws/capture_deployed_service_revisions.sh"
    capture_script = (ROOT / "deploy/aws/capture_deployed_service_revisions.sh").read_text()
    for service in (
        "aiw-dedicated-api",
        "aiw-dedicated-worker",
        "aiw-dedicated-app",
    ):
        assert service in capture_script
    assert "aws ecs describe-services" in capture_script
    assert "prior-task-definitions.tsv" in capture_script
    assert capture_script.count("aws ecs describe-task-definition") == 1
    assert 'prior-${component}-task-definition.json' in capture_script
    for component in ("api", "worker", "app"):
        assert f"capture_task_definition {component} " in capture_script

    assert schema["run"].strip() == f"source {SCHEMA_ACK_SCRIPT}"
    schema_script = (ROOT / SCHEMA_ACK_SCRIPT).read_text()
    assert 'deployed_commit="$DEPLOYED_API_SHA"' in schema_script
    assert "git merge-base --is-ancestor" in schema_script
    assert "git diff --quiet" in schema_script
    assert "apps/api/alembic" in schema_script
    assert "apps/api/app/models" in schema_script

    render_script = render["run"]
    assert "python apps/api/scripts/derive_aws_service_release_env.py" in render_script
    assert '--api-task-definition "$RUNNER_TEMP/prior-api-task-definition.json"' in render_script
    assert '--worker-task-definition "$RUNNER_TEMP/prior-worker-task-definition.json"' in render_script
    assert '--app-task-definition "$RUNNER_TEMP/prior-app-task-definition.json"' in render_script
    assert '--aws-account-id "$AWS_ACCOUNT_ID"' in render_script
    assert '--aws-region "$AWS_REGION"' in render_script
    assert '--api-image "$registry/aiw-api:${RELEASE_SHA}"' in render_script
    assert '--app-image "$registry/aiw-app:${RELEASE_SHA}"' in render_script
    assert '--git-sha "$RELEASE_SHA"' in render_script
    assert '--build-id "$BUILD_ID"' in render_script
    fast_lane = (
        (ROOT / "deploy/aws/release_fast_lane.sh").read_text()
        .split("render)\n", maxsplit=1)[1].split("\nplan)", maxsplit=1)[0]
    )
    for script, sha in ((render_script, "$RELEASE_SHA"), (fast_lane, "$SHA")):
        assert f'git tag --points-at "{sha}"' in script
        assert "grep -E '^v[0-9]+\\.[0-9]+\\.[0-9]+$'" in script
        assert 'git cat-file -t "refs/tags/$tag"' in script
        assert '[[ "$tag_type" == tag ]]' in script
        assert '--release-tag "$RELEASE_TAG"' in script
    assert "REQUESTED_TAG" not in render["env"]  # Inherits the dispatch input.
    assert '"$RELEASE_TAG" != "$REQUESTED_TAG"' in render_script
    assert render_script.index('"$RELEASE_TAG" != "$REQUESTED_TAG"') < render_script.index(
        "python apps/api/scripts/derive_aws_service_release_env.py"
    )
    assert '--output "$RUNNER_TEMP/aws-service-release.env"' in render_script
    assert "python apps/api/scripts/render_aws_deploy_templates.py" in render_script
    assert '--env-file "$RUNNER_TEMP/aws-service-release.env"' in render_script
    assert '--output-dir "$RUNNER_TEMP/rendered"' in render_script
    assert "--service-task-definitions-only" in render_script
    assert "--service-component api" in render_script
    assert "--service-component worker" in render_script
    assert "--service-component app" in render_script
