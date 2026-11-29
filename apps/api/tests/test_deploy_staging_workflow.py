import json
import os
import subprocess
from pathlib import Path
import re

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "deploy-staging.yml"
SCHEMA_ACK_SCRIPT = "deploy/aws/check_workflow_schema_ack.sh"
ARM_CANARY_PATH = ROOT / ".github" / "workflows" / "arm-canary.yml"

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    # PyYAML's YAML 1.1 resolver treats the unquoted GitHub Actions key `on`
    # as a boolean. Accept either representation without weakening the contract.
    return workflow.get("on", workflow.get(True))


def test_staging_deploy_is_dispatch_only_confirmed_and_serialized() -> None:
    workflow = _workflow()

    triggers = _triggers(workflow)
    assert set(triggers) == {"workflow_dispatch"}
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert "git_sha" not in inputs
    assert "release_tag" not in inputs
    assert inputs["revision"] == {
        "description": "A full 40-character commit sha on main, or a signed annotated release tag vMAJOR.MINOR.PATCH",
        "required": True,
        "type": "string",
    }
    assert inputs["confirmation"]["required"] is True
    assert inputs["force_full_deploy"] == {
        "description": "Deploy API/worker and app even when their inputs are unchanged",
        "required": False,
        "type": "boolean",
        "default": False,
    }

    assert workflow["concurrency"] == {
        "group": "deploy-staging",
        "cancel-in-progress": False,
    }
    assert workflow["permissions"] == {"actions": "read", "contents": "read"}


def test_validation_binds_verified_release_and_required_successful_checks() -> None:
    workflow = _workflow()
    validate = workflow["jobs"]["validate"]
    tag_gate, checkout, gate = validate["steps"]

    assert validate["runs-on"] == "ubuntu-latest"
    assert "environment" not in validate
    assert "RELEASE_TAGGER_ALLOWLIST" not in workflow["env"]
    assert workflow["env"]["REQUESTED_TAG"] == (
        "${{ inputs.revision }}"
    )
    assert validate["outputs"] == {"release_sha": "${{ steps.release_tag.outputs.sha }}"}
    assert not any(token in str(validate) for token in ("secrets.", "vars."))
    assert tag_gate["id"] == "release_tag"
    assert tag_gate["env"] == {
        "GH_TOKEN": "${{ github.token }}",
    }
    tag_script = tag_gate["run"]
    assert r"^v[0-9]+\.[0-9]+\.[0-9]+$" in tag_script
    assert "git/ref/tags/${REQUESTED_TAG}" in tag_script
    assert '.type == "tag"' in tag_script
    assert "git/tags/${tag_object_sha}" in tag_script
    assert '--arg tag "$REQUESTED_TAG"' in tag_script
    assert ".tag == $tag" in tag_script
    assert ".verification.verified == true" in tag_script
    assert '.verification.reason == "valid"' in tag_script
    assert '.object.type == "commit"' in tag_script
    assert tag_script.index(".verification.verified") < tag_script.index("$GITHUB_OUTPUT")
    assert all("aws " not in step.get("run", "") for step in validate["steps"])
    assert all("uses" not in step or step is checkout for step in validate["steps"])
    assert workflow["jobs"]["deploy"]["needs"] == "validate"

    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"] == {
        "fetch-depth": 0,
        "ref": "${{ steps.release_tag.outputs.sha }}",
        "persist-credentials": False,
    }

    script = gate["run"]
    assert gate["env"] == {
        "CONFIRMATION": "${{ inputs.confirmation }}",
        "REQUESTED_SHA": "${{ steps.release_tag.outputs.sha }}",
        "GH_TOKEN": "${{ github.token }}",
    }
    assert "deploy-staging" in script
    assert "^[0-9a-f]{40}$" in script
    assert "$GITHUB_EVENT_NAME" not in script
    assert "$GITHUB_SHA" not in script
    assert "refs/heads/main" in script
    assert "git/ref/heads/main" in script
    assert 'compare/${current_main}...${REQUESTED_SHA}' in script
    assert '.release-please-manifest.json' in script

    # The required-checks gate runs inside the deploy job
    # (between the image builds and AWS authentication) so CI overlaps the
    # builds; validate checks ancestry and, for tags, signatures and the manifest. The gate's own
    # content and ordering are pinned by
    # test_ci_gate_runs_after_builds_and_before_aws_auth below.
    deploy_steps = workflow["jobs"]["deploy"]["steps"]
    gate_scripts = [
        step.get("run", "")
        for step in deploy_steps
        if "api-ci.yml secret-scan.yml" in step.get("run", "")
    ]
    assert len(gate_scripts) == 1
    gate_script = gate_scripts[0]
    assert "workflow_runs" in gate_script
    assert "head_sha == $sha" in gate_script
    assert 'conclusion == "success"' in gate_script
    assert 'event == "push"' in gate_script
    assert 'head_branch == "main"' in gate_script
    assert 'release_gate_sha.py --release-sha "$RELEASE_SHA"' in gate_script
    assert '-f head_sha="$gate_sha"' in gate_script
    assert 'gate sha $gate_sha' in gate_script
    assert "deadline=$((SECONDS + 1500))" in gate_script
    assert "SECONDS >= deadline" in gate_script


def test_ci_gate_runs_after_builds_and_before_aws_auth() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]

    def index_where(predicate):
        matches = [i for i, step in enumerate(steps) if predicate(step)]
        assert len(matches) == 1
        return matches[0]

    build = index_where(
        lambda s: s.get("run") == "bash deploy/aws/build_workflow_release_images.sh"
    )
    reconfirm = index_where(
        lambda s: s.get("name") == "Reconfirm release is on main before AWS authentication"
    )
    gate = index_where(
        lambda s: "api-ci.yml secret-scan.yml" in s.get("run", "")
    )
    aws_auth = index_where(
        lambda s: str(s.get("uses", "")).startswith(
            "aws-actions/configure-aws-credentials@"
        )
    )
    # Credentials are requested only after the release commit is re-pinned
    # to main history and proven green — building images needs no AWS access.
    assert build < reconfirm < gate < aws_auth


@pytest.mark.parametrize(
    ("confirmation", "ref", "status", "manifest", "error"),
    [
        ("deploy-staging", "refs/heads/main", "identical", '{".":"0.1.1"}', None),
        ("deploy-staging", "refs/heads/main", "behind", '{".":"0.1.1"}', None),
        ("", "refs/heads/main", "behind", '{".":"0.1.1"}', "confirmation"),
        ("deploy-staging", "refs/heads/other", "behind", '{".":"0.1.1"}', "refs/heads/main"),
        ("deploy-staging", "refs/heads/main", "ahead", '{".":"0.1.1"}', "not on main"),
        ("deploy-staging", "refs/heads/main", "diverged", '{".":"0.1.1"}', "not on main"),
        ("deploy-staging", "refs/heads/main", "behind", '{".":"0.1.2"}', "does not match"),
        ("deploy-staging", "refs/heads/main", "behind", '{}', "manifest"),
        ("deploy-staging", "refs/heads/main", "behind", 'invalid json', "manifest"),
    ],
)
def test_revision_gate_checks_confirmation_main_ancestry_and_tagged_manifest(
    tmp_path, confirmation, ref, status, manifest, error
) -> None:
    script = _workflow()["jobs"]["validate"]["steps"][-1]["run"]
    (tmp_path / "manifest.json").write_text(manifest)
    result = subprocess.run(
        ["bash", "-c", r'''
gh() {
  case "$*" in
    "api repos/test/repo/git/ref/heads/main --jq .object.sha") printf '%s\n' "$MAIN_SHA" ;;
    "api repos/test/repo/compare/$MAIN_SHA...$REQUESTED_SHA --jq .status") printf '%s\n' "$COMPARE_STATUS" ;;
    *) echo "unexpected GitHub call: $*" >&2; return 90 ;;
  esac
}
git() {
  [[ "$*" == "show $REQUESTED_SHA:.release-please-manifest.json" ]] || return 91
  cat "$FIXTURES/manifest.json"
}
''' + script],
        env={
            **os.environ, "FIXTURES": str(tmp_path), "GITHUB_REPOSITORY": "test/repo",
            "REQUESTED_TAG": "v0.1.1", "REQUESTED_SHA": "a" * 40,
            "MAIN_SHA": "b" * 40, "GITHUB_SHA": "b" * 40,
            "GITHUB_REF": ref,
            "CONFIRMATION": confirmation, "COMPARE_STATUS": status,
        },
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is (error is None), result.stderr
    if error:
        assert error in result.stderr


@pytest.mark.parametrize(
    ("revision", "status", "error"),
    [
        ("a" * 40, "identical", None),
        ("a" * 40, "behind", None),
        ("a" * 40, "ahead", "not on main"),
        ("a" * 40, "diverged", "not on main"),
        ("a" * 40, "unavailable", "check GitHub API access and retry"),
        ("a" * 39, "behind", "40-character"),
        ("a" * 41, "behind", "40-character"),
        ("A" * 40, "behind", "lowercase"),
        ("g" * 40, "behind", "40-character"),
        ("main", "behind", "40-character"),
    ],
)
def test_sha_revision_skips_tag_and_manifest_checks_but_requires_main(
    tmp_path, revision, status, error
) -> None:
    resolve, _, verify = _workflow()["jobs"]["validate"]["steps"]
    output = tmp_path / "output"
    calls = tmp_path / "calls"
    result = subprocess.run(
        ["bash", "-c", r'''
gh() {
  printf '%s\n' "$*" >>"$CALLS"
  case "$*" in
    "api repos/test/repo/git/ref/heads/main --jq .object.sha") printf '%s\n' "$MAIN_SHA" ;;
    "api repos/test/repo/compare/$MAIN_SHA...$REQUESTED_SHA --jq .status")
      [[ "$COMPARE_STATUS" != unavailable ]] || return 1
      printf '%s\n' "$COMPARE_STATUS" ;;
    *) echo "unexpected GitHub call: $*" >&2; return 90 ;;
  esac
}
git() { echo "unexpected git call: $*" >&2; return 91; }
''' + resolve["run"] + '\nREQUESTED_SHA="$(cut -d= -f2 "$GITHUB_OUTPUT")"\n' + verify["run"]],
        env={
            **os.environ, "GITHUB_REPOSITORY": "test/repo",
            "REQUESTED_TAG": revision, "MAIN_SHA": "b" * 40,
            "GITHUB_REF": "refs/heads/main", "CONFIRMATION": "deploy-staging",
            "COMPARE_STATUS": status, "GITHUB_OUTPUT": str(output), "CALLS": str(calls),
        },
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is (error is None), result.stderr
    assert "unexpected" not in result.stderr
    if error:
        assert error in result.stderr
    if revision == "a" * 40:
        assert output.read_text() == f"sha={revision}\n"
        assert calls.read_text().splitlines() == [
            "api repos/test/repo/git/ref/heads/main --jq .object.sha",
            f"api repos/test/repo/compare/{'b' * 40}...{revision} --jq .status",
        ]
    else:
        assert not output.exists()
        assert not calls.exists()


@pytest.mark.parametrize("state", ["success", "failed", "pending", "missing"])
def test_ci_gate_reports_exact_runs_and_recovery_steps(tmp_path, state) -> None:
    script = next(
        step["run"] for step in _workflow()["jobs"]["deploy"]["steps"]
        if step.get("name") == "Require green main push checks before AWS authentication"
    )
    sha = "a" * 40
    gate_sha = "b" * 40
    conclusions = ["cancelled", "failure"] if state == "failed" else ["success"]
    runs = [
        {
            "id": 101 + index, "head_sha": gate_sha, "head_branch": "main", "event": "push",
            "status": "in_progress" if state == "pending" else "completed",
            "conclusion": None if state == "pending" else conclusion,
        }
        for index, conclusion in enumerate(conclusions)
    ] if state != "missing" else []
    fixtures = tmp_path / "runs.json"
    fixtures.write_text(json.dumps({"workflow_runs": runs + [{
        "id": 999, "head_sha": sha, "head_branch": "main", "event": "push",
        "status": "completed", "conclusion": "success",
    }]}))
    result = subprocess.run(
        ["bash", "-c", r'''
python() {
  [[ "$*" == "apps/api/scripts/release_gate_sha.py --release-sha $RELEASE_SHA" ]] || return 90
  printf '{"gate_sha":"%s","release_sha":"%s","reason":"metadata merge"}\n' "$TEST_GATE_SHA" "$RELEASE_SHA"
}
gh() { printf '%s\n' "$*" >>"$GH_LOG"; cat "$RUNS"; }
sleep() { SECONDS=2000; }
''' + script],
        env={
            **os.environ, "RUNS": str(fixtures), "GITHUB_REPOSITORY": "test/repo",
            "GITHUB_ENV": str(tmp_path / "env"), "RELEASE_SHA": sha, "REQUESTED_TAG": "v0.1.1",
            "TEST_GATE_SHA": gate_sha, "GH_LOG": str(tmp_path / "gh.log"),
        },
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is (state == "success"), result.stderr
    assert f"gate sha {gate_sha} (metadata merge)" in result.stdout
    calls = (tmp_path / "gh.log").read_text().splitlines()
    assert all(f"-f head_sha={gate_sha}" in call and "-f event=push" in call for call in calls)
    if state == "success":
        assert len(calls) == 2
        assert "api-ci.yml/runs" in calls[0]
        assert "secret-scan.yml/runs" in calls[1]
    if state != "success":
        assert "api-ci and secret-scan push runs succeeded" in result.stderr
    if state in {"failed", "pending"}:
        for expected in (
            "wait for success",
            "dispatch deploy-staging", "revision=v0.1.1",
        ):
            assert expected in result.stderr
    if state == "failed":
        assert "run 101: cancelled" in result.stderr
        assert "run 102: failure" in result.stderr
        assert (
            "rerun the unsuccessful push run with gh run rerun <id> (the rerun keeps the commit)\n"
        ) in result.stderr
        assert "concurrency group" not in result.stderr
    if state in {"missing", "pending"}:
        assert "deadline" in result.stderr
        assert "gh run rerun" not in result.stderr
        assert "rerun when" not in result.stderr
    if state == "pending":
        assert "run 101: in_progress" in result.stderr
        assert "null" not in result.stderr
    if state == "missing":
        assert result.stderr.splitlines()[1:] == [
            "no main push run exists for this commit",
            "or release a commit whose api-ci and secret-scan push runs succeeded",
        ]


@pytest.mark.parametrize("lane", ["workflow", "fast_lane"])
def test_render_selects_owner_tag_when_component_tag_is_also_present(lane) -> None:
    if lane == "workflow":
        source = next(
            step["run"] for step in _workflow()["jobs"]["deploy"]["steps"]
            if step.get("name") == "Derive and render selected service task definitions"
        )
    else:
        source = (ROOT / "deploy/aws/release_fast_lane.sh").read_text()
    tag_assignment = re.split(r'\n\s*\)"', source.split('RELEASE_TAG="$(', 1)[1], maxsplit=1)[0]
    script = 'RELEASE_TAG="$(' + tag_assignment + '\n)"'
    result = subprocess.run(
        ["bash", "-c", r'''
set -euo pipefail
SHA=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; RELEASE_SHA="$SHA"
git() {
  case "$*" in
    "tag --points-at $SHA") printf '%s\n' ai-ready-workforce-v0.1.1 v0.1.1 ;;
    "cat-file -t refs/tags/v0.1.1") printf 'tag\n' ;;
    *) echo "unexpected git call: $*" >&2; return 90 ;;
  esac
}
''' + script + '\nprintf "%s\\n" "$RELEASE_TAG"'],
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "v0.1.1"


@pytest.mark.parametrize(
    ("revision", "tag", "success"),
    [
        ("v0.1.1", "v0.1.1", True),
        ("v0.1.1", "", False),
        ("v0.1.1", "v0.1.2", False),
        ("a" * 40, "", True),
        ("a" * 40, "v0.1.1", True),
    ],
)
def test_render_requires_tag_equality_only_for_tag_revisions(revision, tag, success) -> None:
    source = next(
        step["run"] for step in _workflow()["jobs"]["deploy"]["steps"]
        if step.get("name") == "Derive and render selected service task definitions"
    )
    script = 'RELEASE_TAG="$(' + source.split('RELEASE_TAG="$(', maxsplit=1)[1].split(
        "\npython apps/api/scripts/derive_aws_service_release_env.py", maxsplit=1
    )[0]
    result = subprocess.run(
        ["bash", "-c", r'''
set -euo pipefail
git() {
  case "$*" in
    "tag --points-at $RELEASE_SHA") printf '%s\n' "$TEST_TAG" ;;
    "cat-file -t refs/tags/$TEST_TAG") printf 'tag\n' ;;
    *) echo "unexpected git call: $*" >&2; return 90 ;;
  esac
}
''' + script + '\nprintf "release_tag=%s\\n" "$RELEASE_TAG"'],
        env={
            **os.environ, "REQUESTED_TAG": revision, "RELEASE_SHA": "a" * 40,
            "TEST_TAG": tag,
        },
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is success, result.stderr
    if success:
        assert result.stdout == f"release_tag={tag}\n"
    else:
        assert result.stderr == (
            "annotated release tag at the release SHA does not match revision; "
            "check for moved or duplicate version tags before retrying\n"
        )


def test_release_images_build_before_exact_account_oidc_authentication() -> None:
    workflow = _workflow()
    deploy = workflow["jobs"]["deploy"]

    assert deploy["needs"] == "validate"
    assert deploy["environment"] == "staging"
    assert deploy["permissions"] == {
        "actions": "read",
        "contents": "read",
        "id-token": "write",
    }
    assert all(
        job_name == "deploy" or "id-token" not in job.get("permissions", {})
        for job_name, job in workflow["jobs"].items()
    )

    steps = deploy["steps"]
    named = {
        step.get("name", step.get("uses")): (index, step)
        for index, step in enumerate(steps)
    }
    checkout = steps[1]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"] == {
        "fetch-depth": 0,
        "fetch-tags": True,
        "ref": "${{ needs.validate.outputs.release_sha }}",
        "persist-credentials": False,
    }

    buildx_index, buildx = named["Set up pinned Buildx"]
    runtime_index, runtime = named["Expose GitHub runtime for build cache"]
    build_index, build = named["Build API and app images before AWS authentication"]
    recheck_index, recheck = named["Reconfirm release is on main before AWS authentication"]
    auth_index, auth = named["Configure staging AWS credentials"]
    assert re.fullmatch(r"docker/setup-buildx-action@[0-9a-f]{40}", buildx["uses"])
    assert re.fullmatch(r"crazy-max/ghaction-github-runtime@[0-9a-f]{40}", runtime["uses"])
    build_script = (ROOT / build["run"].removeprefix("bash ")).read_text()
    assert build_script.count("docker buildx build") == 2
    assert deploy["runs-on"] == "ubuntu-24.04-arm"
    assert build_script.count("--platform linux/arm64") == 2
    assert build_script.count("--load") == 2
    assert build_script.count('--build-arg GIT_SHA="$RELEASE_SHA"') == 2
    assert build_script.count('--build-arg BUILD_ID="$BUILD_ID"') == 2
    # Both builds run backgrounded and joined; a failed join fails the step.
    assert build_script.count("--cache-to type=gha") == 2
    assert 'wait "$api_pid"' in build_script
    assert 'wait "$app_pid"' in build_script
    assert buildx_index < runtime_index < build_index < auth_index
    assert build_index < recheck_index < auth_index
    assert recheck["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "git/ref/heads/main" in recheck["run"]
    assert 'compare/${current_main}...${RELEASE_SHA}' in recheck["run"]

    assert re.fullmatch(r"aws-actions/configure-aws-credentials@[0-9a-f]{40}", auth["uses"])
    assert auth["with"] == {
        "aws-region": "us-east-1",
        "role-session-name": "aiw-staging-${{ github.run_id }}-${{ github.run_attempt }}",
        "role-to-assume": (
            "arn:aws:iam::${{ secrets.AWS_ACCOUNT_ID }}:role/aiw-staging-github-release"
        ),
        "allowed-account-ids": "${{ secrets.AWS_ACCOUNT_ID }}",
        "mask-aws-account-id": "true",
    }


def test_retries_reuse_only_images_with_commit_stable_build_identity() -> None:
    workflow = _workflow()
    deploy = workflow["jobs"]["deploy"]

    assert deploy["env"]["RELEASE_SHA"] == "${{ needs.validate.outputs.release_sha }}"
    assert deploy["env"]["BUILD_ID"] == "git-${{ needs.validate.outputs.release_sha }}"
    auth = next(
        step
        for step in deploy["steps"]
        if step.get("name") == "Configure staging AWS credentials"
    )
    assert auth["with"]["role-session-name"] == (
        "aiw-staging-${{ github.run_id }}-${{ github.run_attempt }}"
    )

    publish = next(
        step
        for step in deploy["steps"]
        if step.get("name") == "Publish or verify immutable images"
    )["run"]
    assert 'org.opencontainers.image.version' in publish
    assert '"$local_build_id" != "$BUILD_ID"' in publish
    assert '"$remote_build_id" != "$BUILD_ID"' in publish
    assert "existing immutable tag has mismatched build provenance" in publish


@pytest.mark.parametrize(
    ("release", "tag_type", "verify_status", "tag_name", "manifest", "error"),
    [
        ("a" * 40, "", "0", "", "", None),
        ("v1.2.3", "tag", "0", "v1.2.3", '{".":"1.2.3"}', None),
        ("v1.2", "tag", "0", "", "", "vMAJOR.MINOR.PATCH"),
        ("v1.2.3", "commit", "0", "", "", "annotated"),
        ("v1.2.3", "tag", "1", "v1.2.3", "", "signature verification failed"),
        ("v1.2.3", "tag", "0", "v0.0.9", '{".":"1.2.3"}', "tag name v0.0.9 does not match v1.2.3"),
        ("v1.2.3", "tag", "0", "v1.2.3", '{".":"1.2.4"}', "does not match manifest version 1.2.4"),
        ("v1.2.3", "tag", "0", "v1.2.3", '{}', "manifest is missing or invalid"),
        ("v1.2.3", "tag", "0", "v1.2.3", 'invalid json', "manifest is missing or invalid"),
    ],
)
def test_fast_lane_resolves_only_verified_annotated_tags(
    tmp_path, monkeypatch, release, tag_type, verify_status, tag_name, manifest, error
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git = bin_dir / "git"
    git.write_text(r"""#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$TEST_GIT_LOG"
case "$*" in
  '-C '*' rev-parse --show-toplevel') printf '%s\n' "$TEST_REPO_ROOT" ;;
  'cat-file -t refs/tags/v1.2.3') printf '%s\n' "$TEST_TAG_TYPE" ;;
  'cat-file tag refs/tags/v1.2.3') printf 'object %s\ntype commit\ntag %s\n\ntag v9.9.9 in the message\n' "$TEST_RELEASE_SHA" "$TEST_TAG_NAME" ;;
  'verify-tag refs/tags/v1.2.3') exit "$TEST_VERIFY_STATUS" ;;
  'rev-parse --verify refs/tags/v1.2.3^{commit}') printf '%s\n' "$TEST_RELEASE_SHA" ;;
  "show $TEST_RELEASE_SHA:.release-please-manifest.json") printf '%s\n' "$TEST_MANIFEST" ;;
  *) echo "unexpected git command: $*" >&2; exit 90 ;;
esac
""")
    python = bin_dir / "python"
    python.write_text(r"""#!/usr/bin/env bash
set -euo pipefail
while [[ $# -gt 0 ]]; do
  if [[ "$1" == --release-sha ]]; then
    printf '%s\n' "$2" >"$TEST_PLANNED_SHA"
    break
  fi
  shift
done
printf '{"deploy_api_worker":false,"deploy_app":false,"roll_app_after_api":false,"deployed_api_sha":"%s","deployed_app_sha":"%s","reasons":[]}\n' "$TEST_RELEASE_SHA" "$TEST_RELEASE_SHA"
""")
    for executable in (git, python):
        executable.chmod(0o755)
    git_log = tmp_path / "git.log"
    planned_sha = tmp_path / "planned-sha"
    sha = "a" * 40
    work = tmp_path / "work"
    work.mkdir()
    (work / "prior-task-definitions.tsv").touch()
    (work / "rendered").mkdir()
    (work / "rendered/.complete").touch()
    for key, value in {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "AIW_FAST_LANE_CAFFEINATED": "1",
        "AIW_FAST_LANE_PLAN_ONLY": "1",
        "AIW_FAST_LANE_WORK": str(tmp_path / "work"),
        "TEST_REPO_ROOT": str(ROOT),
        "TEST_RELEASE_SHA": sha,
        "TEST_TAG_TYPE": tag_type,
        "TEST_TAG_NAME": tag_name,
        "TEST_MANIFEST": manifest,
        "TEST_VERIFY_STATUS": verify_status,
        "TEST_GIT_LOG": str(git_log),
        "TEST_PLANNED_SHA": str(planned_sha),
    }.items():
        monkeypatch.setenv(key, value)

    result = subprocess.run(
        ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), "plan", release],
        capture_output=True,
        text=True,
    )

    if error:
        assert result.returncode != 0
        assert error in result.stderr
        assert not planned_sha.exists()
    else:
        assert result.returncode == 0, result.stderr
        assert planned_sha.read_text().strip() == sha
        assert "plan OK" in result.stdout
        if release.startswith("v"):
            assert release in result.stdout
            assert sha in result.stdout
        else:
            assert "verify-tag" not in git_log.read_text()
            assert "cat-file" not in git_log.read_text()


@pytest.mark.parametrize("service_account", ["123456789012", "210987654321"])
def test_capture_accepts_only_the_configured_account(tmp_path, service_account) -> None:
    services = [
        {
            "serviceName": f"aiw-dedicated-{component}",
            "taskDefinition": (
                f"arn:aws:ecs:us-east-1:{service_account}:task-definition/aiw-dedicated-{component}:1"
            ),
        }
        for component in ("api", "worker", "app")
    ]
    (tmp_path / "services.json").write_text(json.dumps({"failures": [], "services": services}))
    result = subprocess.run(
        ["bash", "-c", r'''
aws() {
  case "$2" in
    describe-services) cat "$RUNNER_TEMP/services.json" ;;
    describe-task-definition)
      jq -n --arg arn "$6" --arg family "${6##*/}" \
        '{taskDefinition: {taskDefinitionArn: $arn, family: ($family | split(":")[0])}}' ;;
    *) return 90 ;;
  esac
}
source deploy/aws/capture_deployed_service_revisions.sh
'''],
        cwd=ROOT,
        env={**os.environ, "RUNNER_TEMP": str(tmp_path), "AWS_REGION": "us-east-1",
             "AWS_ACCOUNT_ID": "123456789012"},
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is (service_account == "123456789012"), result.stderr
    assert (tmp_path / "prior-api-task-definition.json").exists() is (result.returncode == 0)


def test_release_planner_runs_after_capture_and_drives_each_component_gate() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]
    named = {
        step.get("name", step.get("uses")): (index, step)
        for index, step in enumerate(steps)
    }

    capture_index = named["Capture deployed service revisions"][0]
    plan_index, plan = named["Plan release components"]
    schema_index, schema = named["Reject schema changes from deployed API commit"]
    assert capture_index < plan_index < schema_index
    assert plan["id"] == "release_plan"
    assert plan["env"] == {"FORCE_FULL": "${{ inputs.force_full_deploy }}"}
    plan_script = plan["run"]
    assert "python apps/api/scripts/plan_aws_release_components.py" in plan_script
    for component in ("api", "worker", "app"):
        assert (
            f'--{component}-task-definition '
            f'"$RUNNER_TEMP/prior-{component}-task-definition.json"'
        ) in plan_script
    assert '--release-sha "$RELEASE_SHA"' in plan_script
    assert '--force-full' in plan_script
    assert "deploy_api_worker" in plan_script
    assert "deploy_app" in plan_script
    assert "roll_app_after_api" in plan_script
    assert "deployed_api_sha" in plan_script
    assert "deployed_app_sha" in plan_script
    assert "GITHUB_STEP_SUMMARY" in plan_script

    assert "if" not in schema
    assert schema["env"]["DEPLOYED_API_SHA"] == (
        "${{ steps.release_plan.outputs.deployed_api_sha }}"
    )
    assert schema["run"].strip() == f"source {SCHEMA_ACK_SCRIPT}"
    assert 'deployed_commit="$DEPLOYED_API_SHA"' in (ROOT / SCHEMA_ACK_SCRIPT).read_text()


def test_component_selection_controls_publish_scan_render_and_registration() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]
    named = {
        step.get("name", step.get("uses")): step
        for step in steps
    }
    expected_env = {
        "DEPLOY_API_WORKER": (
            "${{ steps.release_plan.outputs.deploy_api_worker }}"
        ),
        "DEPLOY_APP": "${{ steps.release_plan.outputs.deploy_app }}",
    }

    publish = named["Publish or verify immutable images"]
    scan = named["Require clean ECR scans for OCI arm64 images"]
    render = named["Derive and render selected service task definitions"]
    release = named["Register deploy and verify selected service revisions"]
    for step in (publish, scan, render, release):
        assert expected_env.items() <= step["env"].items()

    publish_script = publish["run"]
    assert '[[ "$DEPLOY_API_WORKER" == "true" ]]' in publish_script
    assert '[[ "$DEPLOY_APP" == "true" ]]' in publish_script
    assert 'publish_or_verify "$API_LOCAL_IMAGE" "$registry/aiw-api"' in publish_script
    assert 'publish_or_verify "$APP_LOCAL_IMAGE" "$registry/aiw-app"' in publish_script
    assert "source deploy/aws/report_workflow_registry_step.sh publish" in publish_script
    assert "api-image-publish.log" in publish_script
    assert "app-image-publish.log" in publish_script

    scan_script = scan["run"]
    assert 'require_clean_scan aiw-api' in scan_script
    assert 'require_clean_scan aiw-app' in scan_script
    assert "source deploy/aws/report_workflow_registry_step.sh scan" in scan_script
    assert "aiw-api-scan.log" in scan_script
    assert "aiw-app-scan.log" in scan_script

    render_script = render["run"]
    assert 'component_args+=(--service-component api)' in render_script
    assert 'component_args+=(--service-component worker)' in render_script
    assert 'component_args+=(--service-component app)' in render_script
    assert '"${component_args[@]}"' in render_script

    release_script = release["run"]
    assert 'if [[ "$DEPLOY_API_WORKER" == "true" ]]' in release_script
    assert 'if [[ "$DEPLOY_APP" == "true" ]]' in release_script
    assert "register_task_definition api aiw-dedicated-api" in release_script
    assert "register_task_definition worker aiw-dedicated-worker" in release_script
    assert "register_task_definition app aiw-dedicated-app" in release_script


def test_mutation_ledger_limits_rollback_and_zero_selection_is_explicit_noop() -> None:
    workflow = _workflow()
    release = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name")
        == "Register deploy and verify selected service revisions"
    )
    script = release["run"]

    assert 'mutation_ledger="$RUNNER_TEMP/mutated-services.tsv"' in script
    update_function = script.split("update_service() {", maxsplit=1)[1].split(
        "\n          }", maxsplit=1
    )[0]
    assert '>>"$mutation_ledger"' in update_function
    assert update_function.index('>>"$mutation_ledger"') < update_function.index(
        "aws ecs update-service"
    )
    rollback = script.split("rollback_on_exit() {", maxsplit=1)[1]
    assert 'done <"$mutation_ledger"' in rollback
    assert 'done <"$prior_revisions"' not in rollback
    assert "manual recovery required" in rollback

    assert 'if [[ "$DEPLOY_API_WORKER" != "true" && "$DEPLOY_APP" != "true" ]]' in script
    noop = script.split(
        'if [[ "$DEPLOY_API_WORKER" != "true" && "$DEPLOY_APP" != "true" ]]',
        maxsplit=1,
    )[1].split("\n          fi", maxsplit=1)[0]
    for component in ("api", "worker", "app"):
        assert (
            f'verify_service_with_retry aiw-dedicated-{component} '
            f'"$(revision_for aiw-dedicated-{component} "$prior_revisions")"'
        ) in noop
    assert "release is an explicit no-op" in noop


def test_rollout_uses_shared_primary_poll_for_release_and_rollback() -> None:
    workflow = _workflow()
    script = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name")
        == "Register deploy and verify selected service revisions"
    )["run"]

    assert "source deploy/aws/wait_for_rollout.sh" in script
    assert 'wait_for_rollout "$AWS_REGION" "$cluster" "$new_revisions" "$@"' in script
    assert 'wait_for_rollout "$AWS_REGION" "$cluster" "$prior_revisions" "$@"' in script
    assert "aws ecs wait services-stable" not in script
    assert next(
        step for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name") == "Register deploy and verify selected service revisions"
    )["env"]["ROLL_APP_AFTER_API"] == "${{ steps.release_plan.outputs.roll_app_after_api }}"


def _service_state(component: str, state: str = "COMPLETED") -> dict:
    return {
        "serviceName": f"aiw-dedicated-{component}", "taskDefinition": "release",
        "desiredCount": 1, "runningCount": 1, "pendingCount": 0,
        "events": [],
        "deployments": [
            {"status": "INACTIVE", "taskDefinition": "prior", "rolloutState": "FAILED"},
            {"id": "new", "status": "PRIMARY", "taskDefinition": "release",
             "rolloutState": state, "desiredCount": 1, "runningCount": 1, "failedTasks": 0},
        ],
    }


def _run_rollout_poll(tmp_path: Path, responses: list[dict], *, timeout: bool = False):
    for index, response in enumerate(responses):
        (tmp_path / f"{index}.json").write_text(json.dumps(response))
    (tmp_path / "revisions.tsv").write_text("aiw-dedicated-api\trelease\naiw-dedicated-worker\trelease\n")
    (tmp_path / "calls").touch()
    return subprocess.run(
        ["bash", "-c", r'''
set -euo pipefail
source "$POLL_SCRIPT"
aws() {
  [[ "$*" == "ecs describe-services --region us-east-1 --cluster test --services aiw-dedicated-api aiw-dedicated-worker --output json" ]] || return 90
  count=$(awk 'END {print NR}' "$FIXTURES/calls")
  printf 'read\n' >>"$FIXTURES/calls"
  (( count < RESPONSE_COUNT )) || count=$((RESPONSE_COUNT - 1))
  cat "$FIXTURES/$count.json"
}
sleep() {
  printf '%s\n' "$1" >>"$FIXTURES/sleeps"
  if [[ "$TEST_TIMEOUT" == true ]]; then SECONDS=1000; fi
}
wait_for_rollout us-east-1 test "$FIXTURES/revisions.tsv" aiw-dedicated-api aiw-dedicated-worker
'''],
        env={**os.environ, "POLL_SCRIPT": str(ROOT / "deploy/aws/wait_for_rollout.sh"),
             "FIXTURES": str(tmp_path), "RESPONSE_COUNT": str(len(responses)),
             "TEST_TIMEOUT": str(timeout).lower()},
        capture_output=True, text=True, timeout=5,
    )


def test_rollout_poll_waits_for_all_primaries_and_logs_only_state_changes(tmp_path) -> None:
    pending = {"failures": [], "services": [_service_state("api"), _service_state("worker", "IN_PROGRESS")]}
    complete = {"failures": [], "services": [_service_state("api"), _service_state("worker")]}
    result = _run_rollout_poll(tmp_path, [pending, pending, complete])
    assert result.returncode == 0, result.stderr
    states = [line for line in result.stdout.splitlines() if "state=" in line]
    assert len(states) == 3
    assert all(re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ ", line) for line in states)
    assert (tmp_path / "sleeps").read_text().splitlines() == ["5", "5"]
    assert result.stdout.splitlines()[-2:] == [
        "aiw-dedicated-api\trelease\t1\t1\t0\t2",
        "aiw-dedicated-worker\trelease\t1\t1\t0\t2",
    ]


@pytest.mark.parametrize("failure", [
    "FAILED", "rollback_ACTIVE", "rollback_INACTIVE", "revision", "service_count",
    "primary_count", "missing_service", "missing_primary",
])
def test_rollout_poll_fails_closed(tmp_path, failure) -> None:
    response = {"failures": [], "services": [_service_state("api"), _service_state("worker")]}
    worker = response["services"][1]
    rollout_failed = failure in {"FAILED", "rollback_ACTIVE", "rollback_INACTIVE"}
    if rollout_failed:
        deployment = worker["deployments"][1]
        deployment["rolloutState"] = "FAILED"
        if failure != "FAILED":
            worker["taskDefinition"] = "prior"
            worker["deployments"][0].update(status="PRIMARY", rolloutState="COMPLETED")
            deployment["status"] = failure.removeprefix("rollback_")
            deployment["rolloutStateReason"] = "deployment circuit breaker: task failed to start"
        worker["events"] = [
            {"createdAt": f"2026-10-13T12:00:{index:02d}Z", "message": f"deployment event {index}"}
            for index in range(11)
        ]
    elif failure == "revision":
        worker["taskDefinition"] = worker["deployments"][1]["taskDefinition"] = "prior"
    elif failure == "service_count":
        worker["runningCount"] = 0
    elif failure == "primary_count":
        worker["deployments"][1]["runningCount"] = 0
    elif failure == "missing_service":
        response["services"].pop()
    else:
        worker["deployments"].pop()
    timeout = failure in {"revision", "service_count", "primary_count"}
    result = _run_rollout_poll(tmp_path, [response], timeout=timeout or failure.startswith("rollback_"))
    assert result.returncode == 1
    if rollout_failed:
        reason = "no reason reported" if failure == "FAILED" else "deployment circuit breaker: task failed to start"
        assert result.stderr.splitlines() == [
            f"aiw-dedicated-worker rollout failed: {reason}",
            *[f"{event['createdAt']} {event['message']}" for event in worker["events"][:10]],
        ]
        assert (tmp_path / "calls").read_text().splitlines() == ["read"]
        assert not (tmp_path / "sleeps").exists()
    elif timeout:
        assert "within 900 seconds" in result.stderr
    else:
        assert "10 consecutive attempts" in result.stderr
        assert (tmp_path / "sleeps").read_text().splitlines() == ["5"] * 9


@pytest.mark.parametrize(("deploy_api", "deploy_app", "after_api", "lane"), [
    (True, True, False, "workflow"),
    (True, True, True, "workflow"),
    (True, False, True, "workflow"),
    (False, True, True, "workflow"),
    (False, False, True, "workflow"),
    (True, True, False, "roll"),
    (True, True, True, "roll"),
    (True, False, True, "roll"),
    (False, True, True, "roll"),
    (False, False, True, "roll"),
    (True, True, True, "roll-api-worker"),
    (True, True, True, "roll-app"),
])
def test_release_roll_order_and_legacy_stages(tmp_path, lane, after_api, deploy_api, deploy_app) -> None:
    actions = tmp_path / "actions"
    actions.touch()
    env = {**os.environ, "ACTIONS": str(actions), "DEPLOY_API_WORKER": str(deploy_api).lower(),
           "DEPLOY_APP": str(deploy_app).lower(), "ROLL_APP_AFTER_API": str(after_api).lower(),
           "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    if lane == "workflow":
        source = next(step["run"] for step in _workflow()["jobs"]["deploy"]["steps"]
                      if step.get("name") == "Register deploy and verify selected service revisions")
        script = "rollback_required=true\n" + source.split("\nrollback_required=true\n", 1)[1]
        result = subprocess.run(["bash", "-c", r'''
set -euo pipefail
new_revisions=unused
revision_for() { printf '%s\n' "$1-revision"; }
update_service() { printf 'update %s\n' "${1#aiw-dedicated-}" >>"$ACTIONS"; }
poll_for_services() { printf 'poll %s\n' "${*//aiw-dedicated-/}" >>"$ACTIONS"; }
verify_service_with_retry() { printf 'verify %s\n' "${1#aiw-dedicated-}" >>"$ACTIONS"; }
append_timing_summary() { :; }
''' + script], env=env, capture_output=True, text=True, timeout=5)
    else:
        work = tmp_path / "work"
        work.mkdir()
        (work / "rendered").mkdir()
        (work / "rendered/.complete").touch()
        (work / "plan.json").write_text(json.dumps({"roll_app_after_api": after_api}))
        (work / "plan.tsv").write_text("".join(
            f"aiw-dedicated-{c}\t{'roll' if selected else 'skip'}\tdeployed\n"
            for c, selected in (("api", deploy_api), ("worker", deploy_api), ("app", deploy_app))
        ))
        for filename, revision in (("new-task-definitions.tsv", "release"), ("prior-task-definitions.tsv", "prior")):
            (work / filename).write_text("".join(f"aiw-dedicated-{c}\t{revision}\n" for c in ("api", "worker", "app")))
        (tmp_path / "services.json").write_text(json.dumps({"failures": [], "services": [_service_state(c) for c in ("api", "worker", "app")]}))
        bash_env = tmp_path / "bash-env"
        bash_env.write_text(r'''
authmux() {
  [[ "$*" != "exec -- aws sts get-caller-identity" ]] || return 0
  [[ "$1 $2 $3 $4" == "exec -- aws ecs" ]] || return 90
  shift 4
  case "$1" in
    update-service)
      while [[ "$1" != --service ]]; do shift; done
      printf 'update %s\n' "${2#aiw-dedicated-}" >>"$ACTIONS"
      printf '{}\n' ;;
    describe-services)
      while [[ "$1" != --services ]]; do shift; done
      shift
      local -a services=()
      while [[ "$1" != --output ]]; do services+=("$1"); shift; done
      printf 'poll %s\n' "${services[*]//aiw-dedicated-/}" >>"$ACTIONS"
      jq --argjson names "$(jq -cn --args '$ARGS.positional' "${services[@]}")" \
        '.services |= map(select(.serviceName as $name | $names | index($name)))' "$FIXTURES/services.json" ;;
    *) return 91 ;;
  esac
}
''')
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
        result = subprocess.run(
            ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), lane, sha],
            env={**env, "BASH_ENV": str(bash_env), "AIW_FAST_LANE_WORK": str(work),
                 "AIW_FAST_LANE_CAFFEINATED": "1", "FIXTURES": str(tmp_path)},
            capture_output=True, text=True, timeout=5,
        )
    assert result.returncode == 0, result.stderr
    log = actions.read_text().splitlines()
    mutations = [line for line in log if not line.startswith("verify")]
    backend = ["api", "worker"] if deploy_api and lane != "roll-app" else []
    app = ["app"] if deploy_app and lane != "roll-api-worker" else []
    waves = [backend, app] if after_api else [backend + app]
    expected = [action for wave in waves if wave for action in [
        *(f"update {component}" for component in wave), f"poll {' '.join(wave)}",
    ]]
    assert mutations == expected
    if lane == "workflow" and after_api and deploy_api and deploy_app:
        assert log.index("verify worker") < log.index("update app")


def test_fast_lane_provenance_fallback_keeps_app_after_api(tmp_path) -> None:
    (tmp_path / "prior-task-definitions.tsv").touch()
    (tmp_path / "rendered").mkdir()
    (tmp_path / "rendered/.complete").touch()
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), "plan", sha],
        env={**os.environ, "AIW_FAST_LANE_WORK": str(tmp_path), "AIW_FAST_LANE_CAFFEINATED": "1"},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["deploy_api_worker"] is plan["deploy_app"] is plan["roll_app_after_api"] is True
    assert "roll_app_after_api=true" in result.stderr


def test_final_health_accepts_completed_primary_with_inactive_deployment(tmp_path) -> None:
    source = next(step["run"] for step in _workflow()["jobs"]["deploy"]["steps"]
                  if step.get("name") == "Register deploy and verify selected service revisions")
    verify = "verify_service() (" + source.split("verify_service() (", 1)[1].split("\nverify_service_with_retry()", 1)[0]
    (tmp_path / "service.json").write_text(json.dumps({"failures": [], "services": [_service_state("api")]}))
    (tmp_path / "task-arns.json").write_text(json.dumps({"taskArns": ["task"]}))
    (tmp_path / "tasks.json").write_text(json.dumps({"failures": [], "tasks": [{
        "lastStatus": "RUNNING", "desiredStatus": "RUNNING", "healthStatus": "HEALTHY",
        "taskDefinitionArn": "release", "group": "service:aiw-dedicated-api",
    }]}))
    result = subprocess.run(["bash", "-c", r'''
set -euo pipefail
# macOS Bash 3 lacks the workflow runner's mapfile builtin.
mapfile() {
  task_arns=()
  while IFS= read -r task_arn; do task_arns+=("$task_arn"); done
}
aws() {
  case "$1 $2" in
    "ecs describe-services") cat "$FIXTURES/service.json" ;;
    "ecs list-tasks") cat "$FIXTURES/task-arns.json" ;;
    "ecs describe-tasks") cat "$FIXTURES/tasks.json" ;;
    *) return 90 ;;
  esac
}
''' + verify + '\nverify_service aiw-dedicated-api release'],
        env={**os.environ, "FIXTURES": str(tmp_path), "RUNNER_TEMP": str(tmp_path),
             "AWS_REGION": "us-east-1", "cluster": "test"},
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr


def test_deploys_selected_units_with_exact_health_verification_and_rollback() -> None:
    workflow = _workflow()
    steps = workflow["jobs"]["deploy"]["steps"]
    named = {
        step.get("name", step.get("uses")): (index, step)
        for index, step in enumerate(steps)
    }

    scan_index = named["Require clean ECR scans for OCI arm64 images"][0]
    render_index = named["Derive and render selected service task definitions"][0]
    release_index, release = named["Register deploy and verify selected service revisions"]
    assert scan_index < render_index < release_index

    script = release["run"]
    assert "prior-task-definitions.tsv" in script
    assert "new-task-definitions.tsv" in script
    assert script.count("aws ecs register-task-definition") == 1
    for component in ("api", "worker", "app"):
        assert f"register_task_definition {component} aiw-dedicated-{component}" in script

    assert "rollback_on_exit" in script
    assert "trap rollback_on_exit EXIT" in script
    assert 'aws ecs update-service' in script
    assert '"$prior_revisions"' in script

    api_update = script.index("update_service aiw-dedicated-api")
    worker_update = script.index("update_service aiw-dedicated-worker")
    backend_wait = script.index('poll_for_services "${first_wave[@]}"')
    app_update = script.index("update_service aiw-dedicated-app")
    app_wait = script.index("poll_for_services aiw-dedicated-app")
    assert api_update < worker_update < app_update < backend_wait < app_wait

    assert "poll_for_services" in script
    assert "aws ecs describe-services" in script
    assert "aws ecs list-tasks" in script
    assert "aws ecs describe-tasks" in script
    assert ".taskDefinition == $expected" in script
    assert ".services[0].desiredCount > 0" in script
    assert ".services[0].runningCount == .services[0].desiredCount" in script
    assert ".services[0].pendingCount == 0" in script
    assert 'select(.status == "PRIMARY")' in script
    assert ".[0].failedTasks == 0" in script
    assert '.lastStatus == "RUNNING"' in script
    assert '.healthStatus == "HEALTHY"' in script
    assert ".taskDefinitionArn == $expected" in script
    assert "release_complete=true" in script


def test_service_health_verification_retries_transient_failures_and_stays_bounded() -> None:
    workflow = _workflow()
    script = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name") == "Register deploy and verify selected service revisions"
    )["run"]
    marker = "verify_service_with_retry() {"
    assert marker in script
    for component in ("api", "worker", "app"):
        assert (
            f'verify_service_with_retry aiw-dedicated-{component} '
            f'"${component}_revision"'
        ) in script
    assert 'verify_service_with_retry "$service" "$prior_revision"' in script
    function_source = marker + script.split(marker, maxsplit=1)[1].split(
        "\nrollback_required=false",
        maxsplit=1,
    )[0]

    result = subprocess.run(
        [
            "bash",
            "-c",
            f"""set -euo pipefail
{function_source}
sleep() {{ :; }}
transient_calls=0
verify_service() {{
  transient_calls=$((transient_calls + 1))
  [[ "$transient_calls" -ge 2 ]]
}}
verify_service_with_retry api revision
printf 'transient=%s\\n' "$transient_calls"
failed_calls=0
verify_service() {{
  failed_calls=$((failed_calls + 1))
  return 1
}}
if verify_service_with_retry worker revision; then
  exit 91
fi
printf 'failed=%s\\n' "$failed_calls"
""",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.splitlines() == ["transient=2", "failed=12"]


def test_release_rechecks_main_ancestry_immediately_before_service_mutation() -> None:
    workflow = _workflow()
    release = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name") == "Register deploy and verify selected service revisions"
    )

    assert release["env"]["GH_TOKEN"] == "${{ github.token }}"
    script = release["run"]
    first_update = script.index("update_service aiw-dedicated-api")
    recheck = script.rindex(
        'gh api "repos/${GITHUB_REPOSITORY}/git/ref/heads/main"',
        0,
        first_update,
    )
    assert 'compare/${current_main}...${RELEASE_SHA}' in script[recheck:first_update]
    assert "release commit is not on main" in script[
        recheck:first_update
    ]


@pytest.mark.parametrize("stage", [
    "Reconfirm release is on main before AWS authentication",
    "Register deploy and verify selected service revisions",
])
@pytest.mark.parametrize("status", ["identical", "behind", "ahead", "diverged", "unavailable"])
def test_deploy_rechecks_allow_only_commits_on_main(stage, status) -> None:
    step = next(
        step for step in _workflow()["jobs"]["deploy"]["steps"]
        if step.get("name") == stage
    )
    script = 'if ! current_main="$(' + step["run"].split('if ! current_main="$(')[1]
    script = script.split('\nif [[ "$DEPLOY_API_WORKER"', maxsplit=1)[0]
    result = subprocess.run(
        ["bash", "-c", r'''
set -euo pipefail
gh() {
  case "$*" in
    "api repos/test/repo/git/ref/heads/main --jq .object.sha") printf '%s\n' "$MAIN_SHA" ;;
    "api repos/test/repo/compare/$MAIN_SHA...$RELEASE_SHA --jq .status")
      [[ "$COMPARE_STATUS" != unavailable ]] || return 1
      printf '%s\n' "$COMPARE_STATUS" ;;
    *) echo "unexpected GitHub call: $*" >&2; return 90 ;;
  esac
}
''' + script],
        env={
            **os.environ, "GITHUB_REPOSITORY": "test/repo", "RELEASE_SHA": "a" * 40,
            "MAIN_SHA": "b" * 40, "COMPARE_STATUS": status,
        },
        capture_output=True, text=True, timeout=5,
    )
    assert (result.returncode == 0) is (status in {"identical", "behind"}), result.stderr
    if status in {"ahead", "diverged"}:
        assert "not on main" in result.stderr
    elif status == "unavailable":
        assert "check GitHub API access and retry" in result.stderr


def test_rollback_ownership_decision_is_fail_closed() -> None:
    workflow = _workflow()
    script = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name") == "Register deploy and verify selected service revisions"
    )["run"]
    marker = "rollback_action_for() {"
    assert marker in script
    function_source = marker + script.split(marker, maxsplit=1)[1].split(
        "\nrollback_on_exit() {",
        maxsplit=1,
    )[0]

    for current, expected in (
        ("new-revision", "restore"),
        ("prior-revision", "verify"),
        ("concurrent-revision", "manual"),
    ):
        result = subprocess.run(
            [
                "bash",
                "-c",
                f"set -euo pipefail\n{function_source}\nrollback_action_for \"$1\" \"$2\" \"$3\"",
                "rollback-decision-test",
                current,
                "prior-revision",
                "new-revision",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        assert result.stdout.strip() == expected


def test_concurrent_service_writers_cannot_be_silently_overwritten() -> None:
    workflow = _workflow()
    script = next(
        step
        for step in workflow["jobs"]["deploy"]["steps"]
        if step.get("name") == "Register deploy and verify selected service revisions"
    )["run"]

    first_update = script.index("update_service aiw-dedicated-api")
    baseline_guard = script.rindex(
        "\nassert_captured_revisions_still_current\n",
        0,
        first_update,
    )
    main_recheck = script.rindex(
        'gh api "repos/${GITHUB_REPOSITORY}/git/ref/heads/main"',
        0,
        first_update,
    )
    assert baseline_guard < main_recheck < first_update

    current_revision = script.split(
        "current_service_revision() {", maxsplit=1
    )[1].split("\nassert_captured_revisions_still_current()", maxsplit=1)[0]
    assert "local read_failures=0" in current_revision
    assert "read_failures=$((read_failures + 1))" in current_revision
    assert "read_failures > 3" in current_revision
    assert "sleep 5" in current_revision

    rollback = script.split("rollback_on_exit() {", maxsplit=1)[1]
    assert 'current_revision="$(current_service_revision "$service")"' in rollback
    assert 'new_revision="$(revision_for "$service" "$new_revisions")"' in rollback
    assert (
        'rollback_action_for "$current_revision" "$prior_revision" "$new_revision"'
        in rollback
    )
    assert 'case "$rollback_action" in' in rollback
    assert "manual recovery required" in rollback
    assert "refusing to overwrite it" in rollback


def test_workflow_never_runs_migrations_or_touches_out_of_scope_aws_surfaces() -> None:
    content = WORKFLOW_PATH.read_text(encoding="utf-8")

    for forbidden in (
        "aws ecs run-task",
        "aws ecs create-service",
        "alembic upgrade",
        "aws secretsmanager",
        "aws logs",
        "aws elbv2",
        "aws ec2",
        "aws ses",
        "curl ",
    ):
        assert forbidden not in content


def test_release_provenance_and_build_context_changes_are_ci_gated() -> None:
    api_dockerfile = (ROOT / "apps/api/Dockerfile").read_text(encoding="utf-8")
    app_dockerfile = (ROOT / "apps/app/Dockerfile").read_text(encoding="utf-8")
    for dockerfile in (api_dockerfile, app_dockerfile):
        assert "ARG GIT_SHA" in dockerfile
        assert "ARG BUILD_ID" in dockerfile
        assert 'org.opencontainers.image.revision="${GIT_SHA}"' in dockerfile
        assert 'org.opencontainers.image.version="${BUILD_ID}"' in dockerfile

    dockerignore = set(
        (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    )
    assert {
        "**/.terraform",
        "**/.terraform/**",
        "**/*.tfstate",
        "**/*.tfstate.*",
        "**/*.tfplan",
        "**/backend.hcl",
        "**/backend.s3.tf",
        "**/terraform.tfvars",
        "**/terraform.tfvars.json",
        "**/*.auto.tfvars",
    } <= dockerignore

    api_ci = yaml.safe_load(
        (ROOT / ".github/workflows/api-ci.yml").read_text(encoding="utf-8")
    )
    triggers = _triggers(api_ci)
    # The push trigger carries no paths filter: deploy-staging's validate gate
    # requires a successful push-event api-ci run on the selected gate commit,
    # so every main push (docs-only included) must produce one.
    assert "paths" not in triggers["push"]
    # PRs always produce a check; the plan only exempts named public documents.
    assert set(triggers["pull_request"]["types"]) == {"opened", "synchronize", "reopened", "labeled", "unlabeled"}
    assert triggers["merge_group"]["types"] == ["checks_requested"]


def test_arm_canary_is_manual_native_build_only_and_never_touches_aws() -> None:
    workflow = yaml.safe_load(ARM_CANARY_PATH.read_text(encoding="utf-8"))
    assert set(_triggers(workflow)) == {"workflow_dispatch"}
    assert set(workflow["jobs"]) == {"build"}
    job = workflow["jobs"]["build"]
    assert job["runs-on"] == "ubuntu-24.04-arm"
    assert job["timeout-minutes"] == 60
    assert job["permissions"] == {"contents": "read"}
    buildx = next(step for step in job["steps"] if step.get("name") == "Set up pinned Buildx")
    assert re.fullmatch(
        r"image=public\.ecr\.aws/vend/moby/buildkit:buildx-stable-1@sha256:[0-9a-f]{64}",
        buildx["with"]["driver-opts"],
    )
    content = ARM_CANARY_PATH.read_text(encoding="utf-8")
    assert "uname -m" in content
    assert "docker/setup-buildx-action@" in content
    assert content.count("docker buildx build") == 2
    assert content.count("--platform linux/arm64") == 2
    assert "scope=aiw-api" in content
    assert "scope=aiw-app" in content
    assert "scope=aiw-api-arm" not in content
    assert "scope=aiw-app-arm" not in content
    assert "--push" not in content
    assert "aws " not in content
