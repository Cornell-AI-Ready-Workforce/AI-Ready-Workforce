import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from deploy_scan_helpers import SCAN_CASES, run_scan_gate
from scale_stage_stub import run_scale

ROOT = Path(__file__).resolve().parents[3]
SHA = "a" * 40
DEPLOYED_API_SHA = "b" * 40

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")


# The workflow tests exercise every policy case through the same sourced function.
# Keep the fast-lane wrapper's repo loop, terminal error and quiet-period paths.
@pytest.mark.parametrize(("scenario", "error", "polls"), [
    row for row in SCAN_CASES if row[0] in {
        "clean-settled", "delayed-inspector", "fresh-clean", "late-clean",
        "fresh-clock-skew", "on-push-unscanned", "final-ecr-critical",
    }
])
def test_fast_lane_waits_for_published_scan_findings(tmp_path, scenario, error, polls):
    run_scan_gate(tmp_path, "fast_lane", scenario, error, polls)


def _run_lane(tmp_path, stage, stubs, variables=None, *, cwd=ROOT, repo=ROOT):
    bash_env = tmp_path / "bash-env"
    bash_env.write_text(r'''
authmux() { echo "unexpected authmux: $*" >&2; return 99; }
docker() { echo "unexpected docker: $*" >&2; return 99; }
curl() { echo "unexpected curl: $*" >&2; return 99; }
gh() { echo "unexpected gh: $*" >&2; return 99; }
uv() { echo "unexpected uv: $*" >&2; return 99; }
''' + stubs)
    return subprocess.run(
        ["bash", str(repo / "deploy/aws/release_fast_lane.sh"), stage, SHA],
        env={**os.environ, "BASH_ENV": str(bash_env), "FIXTURES": str(tmp_path),
             "AIW_FAST_LANE_CAFFEINATED": "1", "AIW_FAST_LANE_WORK": str(tmp_path / "work"),
             **(variables or {})},
        cwd=cwd, capture_output=True, text=True, timeout=5,
    )


def test_fast_lane_uses_the_selected_env_file_for_the_registry(tmp_path):
    repo = tmp_path / "test repo"
    deploy = repo / "deploy/aws"
    deploy.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    for name in ("release_fast_lane.sh", "release_checks.sh", "wait_for_rollout.sh"):
        shutil.copyfile(ROOT / "deploy/aws" / name, deploy / name)
    (deploy / ".env").write_text("AIW_AWS_ACCOUNT_ID=999999999999\ntouch decoy-loaded\n")
    fixture_env = tmp_path / "fixture config.env"
    fixture_env.write_text("AIW_AWS_ACCOUNT_ID=123456789012\n")

    result = _run_lane(tmp_path, "push", r'''
authmux() {
  case "$*" in
    'exec -- aws sts get-caller-identity') return 0 ;;
    'exec -- aws ecr get-login-password --region us-east-1') echo fixture-password ;;
    'exec -- aws ecr describe-images '*) return 0 ;;
    *) return 99 ;;
  esac
}
docker() {
  case "$1" in
    login) cat >/dev/null; printf '%s\n' "$5" >"$FIXTURES/registry" ;;
    pull) return 0 ;;
    image) echo "$SHA" ;;
    *) return 99 ;;
  esac
}
''', {"AIW_FAST_LANE_ENV_FILE": str(fixture_env), "AIW_AWS_ACCOUNT_ID": "", "SHA": SHA}, repo=repo)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "registry").read_text().strip() == "123456789012.dkr.ecr.us-east-1.amazonaws.com"
    assert not (repo / "decoy-loaded").exists()


def _write_plan(tmp_path, deploy_api_worker=True, deploy_app=True):
    work = tmp_path / "work"
    (work / "rendered").mkdir(parents=True)
    (work / "rendered/.complete").touch()
    (work / "plan.json").write_text(json.dumps({
        "deploy_api_worker": deploy_api_worker, "deploy_app": deploy_app,
        "roll_app_after_api": False, "deployed_api_sha": DEPLOYED_API_SHA,
        "deployed_app_sha": "c" * 40,
    }))
    (work / "plan.tsv").write_text("".join(
        f"aiw-dedicated-{component}\t{'roll' if selected else 'skip'}\t{deployed}\n"
        for component, selected, deployed in (
            ("api", deploy_api_worker, DEPLOYED_API_SHA),
            ("worker", deploy_api_worker, DEPLOYED_API_SHA),
            ("app", deploy_app, "c" * 40),
        )
    ))
    return work


def test_gate_uses_native_gh_without_aws_login(tmp_path):
    result = _run_lane(tmp_path, "gate", r'''
uv() { printf '{"gate_sha":"%s","reason":"release"}\n' "$SHA"; }
gh() {
  printf '%s\n' "$*" >>"$FIXTURES/gh-calls"
  printf '[{"status":"completed","conclusion":"success"}]\n'
}
''')
    assert result.returncode == 0, result.stderr
    assert "gate OK" in result.stdout
    assert (tmp_path / "gh-calls").read_text().splitlines() == [
        f"run list --commit {SHA} --workflow {name}.yml --event push --json conclusion,status"
        for name in ("api-ci", "secret-scan")
    ]


@pytest.mark.parametrize(("deploy_api_worker", "deploy_app", "body", "api_status", "front", "front_status", "error"), [
    pytest.param(True, True, {"git_sha": SHA}, 0, "200", 0, None, id="full-roll"),
    pytest.param(True, False, {"git_sha": SHA}, 0, "200", 0, None, id="api-worker-only"),
    pytest.param(False, True, {"git_sha": DEPLOYED_API_SHA}, 0, "200", 0, None, id="app-only"),
    pytest.param(False, False, {"git_sha": DEPLOYED_API_SHA}, 0, "200", 0, None, id="no-op"),
    (True, True, {"git_sha": DEPLOYED_API_SHA}, 0, "200", 0, "API git_sha"),
    (False, True, {"git_sha": SHA}, 0, "200", 0, "API git_sha"),
    (False, False, {"git_sha": DEPLOYED_API_SHA[:12]}, 0, "200", 0, "API git_sha"),
    (True, True, None, 22, "200", 0, "API version endpoint could not be read"),
    (True, True, "invalid JSON", 0, "200", 0, "API git_sha"),
    (True, True, {}, 0, "200", 0, "API git_sha"),
    (True, True, {"git_sha": SHA}, 0, "503", 0, "front door is not 200"),
    (True, True, {"git_sha": SHA}, 0, "000", 7, "front door request failed"),
    (True, True, None, 22, "503", 0, "API version endpoint could not be read"),
])
def test_verify_checks_both_results(tmp_path, deploy_api_worker, deploy_app, body, api_status, front, front_status, error):
    _write_plan(tmp_path, deploy_api_worker, deploy_app)
    (tmp_path / "version").write_text(body if isinstance(body, str) else json.dumps(body))
    deploy_env = tmp_path / "verify.env"
    deploy_env.write_text(
        "AIW_AWS_ACCOUNT_ID=123456789012\n"
        "AIW_API_BASE_URL=https://verify-api.example.test/\n"
        "AIW_APP_BASE_URL=https://verify-app.example.test/\n"
    )
    result = _run_lane(tmp_path, "verify", r'''
curl() {
  printf '%s\n' "$*" >>"$FIXTURES/curl-calls"
  case "$*" in
    *https://verify-api.example.test/v1/meta/version)
      cat "$FIXTURES/version"
      return "$API_STATUS" ;;
    *https://verify-app.example.test/)
      while [[ "$1" != -w ]]; do shift; done
      printf '%b' "${2/\%\{http_code\}/$FRONT}"
      return "$FRONT_STATUS" ;;
    *) return 99 ;;
  esac
}
''', {"AIW_FAST_LANE_ENV_FILE": str(deploy_env),
      "API_STATUS": str(api_status), "FRONT": front, "FRONT_STATUS": str(front_status)})
    assert (result.returncode == 0) is (error is None), result.stdout + result.stderr
    assert len((tmp_path / "curl-calls").read_text().splitlines()) == 2
    assert f"front door {front}" in result.stdout
    if api_status == 0:
        assert (tmp_path / "version").read_text() in result.stdout
    if error:
        assert error in result.stderr
    if front == "503":
        assert "front door is not 200" in result.stderr


@pytest.mark.parametrize("missing", ["AIW_API_BASE_URL", "AIW_APP_BASE_URL"])
def test_verify_requires_both_deployment_urls_before_any_http(tmp_path, missing):
    _write_plan(tmp_path)
    variables = {
        "AIW_API_BASE_URL": "https://verify-api.example.test",
        "AIW_APP_BASE_URL": "https://verify-app.example.test",
        missing: "",
    }

    result = _run_lane(tmp_path, "verify", "", variables)

    assert result.returncode == 1
    assert missing in result.stderr
    assert "unexpected curl" not in result.stderr


def test_verify_empty_work_folder_names_required_stages(tmp_path):
    (tmp_path / "work").mkdir()
    result = _run_lane(tmp_path, "verify", "")
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stderr == "missing or invalid API release plan: run render, then plan before verify\n"


@pytest.mark.parametrize("problem", [
    "missing-render", "missing-plan", "missing-json", "non-json", "invalid-selection", "short-sha",
])
def test_verify_refuses_missing_or_invalid_plan_before_http(tmp_path, problem):
    work = _write_plan(tmp_path, False, True)
    plan = work / "plan.json"
    if problem == "missing-render":
        (work / "rendered/.complete").unlink()
    elif problem == "missing-plan":
        (work / "plan.tsv").unlink()
    elif problem == "missing-json":
        plan.unlink()
    elif problem == "non-json":
        plan.write_text("not JSON")
    else:
        payload = json.loads(plan.read_text())
        payload["deploy_api_worker" if problem == "invalid-selection" else "deployed_api_sha"] = (
            "false" if problem == "invalid-selection" else DEPLOYED_API_SHA[:12]
        )
        plan.write_text(json.dumps(payload))
    result = _run_lane(tmp_path, "verify", "")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "run render, then plan before verify" in result.stderr
    assert "unexpected curl" not in result.stderr


def test_missing_one_shot_names_the_overlay_file_before_authentication(tmp_path):
    result = _run_lane(tmp_path, "schema-one-shot-missing", "")
    assert result.returncode == 1
    assert "deploy/aws/one-shots/missing.sql" in result.stderr
    assert "unexpected authmux" not in result.stderr


def test_render_requires_the_ses_identity_domain_before_authentication(tmp_path):
    result = _run_lane(tmp_path, "render", "", {"AIW_SES_IDENTITY_DOMAIN": ""})
    assert result.returncode == 1
    assert "AIW_SES_IDENTITY_DOMAIN" in result.stderr
    assert "unexpected authmux" not in result.stderr


@pytest.mark.parametrize("stage", [
    "push", "scan", "render", "register", "roll", "roll-api-worker", "roll-app",
    "reissue", "schema-one-shot-library-org-read", "scale-worker-1", "scale-api-2",
    "scale-batch", "scale-rest",
    "schema-one-shot-job-attempt-duplicates-read",
    "schema-one-shot-job-attempt-duplicates-repair",
])
def test_aws_stages_check_login_before_other_work(tmp_path, stage):
    result = _run_lane(tmp_path, stage, r'''
git() {
  [[ "$*" == *"rev-parse --show-toplevel" ]] || return 98
  printf 'resolve checkout\n' >>"$FIXTURES/order"
  command git "$@"
}
authmux() {
  printf 'login from %s\n' "$PWD" >>"$FIXTURES/order"
  printf '%s\n' "$*" >>"$FIXTURES/aws-calls"
  [[ "$*" == "exec -- aws sts get-caller-identity" || "$*" == "exec --context aiw-admin -- aws sts get-caller-identity" ]] || return 97
  echo 'authmux: repository context missing' >&2
  return 1
}
''', cwd=tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    if stage.startswith("schema-one-shot-"):
        assert "Schema one-shots require --context aiw-admin" in result.stderr
        assert "authmux aws --context aiw-admin" in result.stderr
        expected_call = "exec --context aiw-admin -- aws sts get-caller-identity"
    else:
        assert "AWS browser login is missing or expired" in result.stderr
        assert "Run authmux aws in a separate terminal" in result.stderr
        expected_call = "exec -- aws sts get-caller-identity"
    assert "authmux: repository context missing" in result.stderr
    assert (tmp_path / "aws-calls").read_text().splitlines() == [
        expected_call,
    ]
    assert (tmp_path / "order").read_text().splitlines() == [
        "resolve checkout", f"login from {ROOT}",
    ]
    assert not (tmp_path / "work").exists()


def test_build_is_not_blocked_by_aws_login(tmp_path):
    result = _run_lane(tmp_path, "build", r'''
git() {
  case "$*" in
    *--show-toplevel) printf '%s\n' "$TEST_ROOT" ;;
    "rev-parse HEAD") printf '%s\n' "$SHA" ;;
    "status --porcelain") printf ' M dirty-file\n' ;;
    *) return 98 ;;
  esac
}
'''.replace("$TEST_ROOT", str(ROOT)))
    assert result.returncode == 1
    assert "dirty tree" in result.stderr
    assert "authmux" not in result.stderr


def test_lane_keeps_mac_awake_on_battery(tmp_path):
    caffeinate = tmp_path / "caffeinate"
    caffeinate.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >"$CAFFEINATE_ARGS"\n')
    caffeinate.chmod(0o755)
    bash_env = tmp_path / "bash-env"
    bash_env.write_text("uname() { echo Darwin; }\n")
    env = {**os.environ, "BASH_ENV": str(bash_env), "PATH": f"{tmp_path}:{os.environ['PATH']}",
           "CAFFEINATE_ARGS": str(tmp_path / "args")}
    env.pop("AIW_FAST_LANE_CAFFEINATED", None)
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), "plan", SHA],
        env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "args").read_text().splitlines() == [
        "-i", str(ROOT / "deploy/aws/release_fast_lane.sh"), "plan", SHA,
    ]


def test_fast_lane_partial_render_blocks_plan_and_register_until_retry(tmp_path) -> None:
    rendered = tmp_path / "rendered"
    tasks = rendered / "ecs/task-definitions"
    tasks.mkdir(parents=True)
    for component in ("api", "worker", "app"):
        (tasks / f"{component}.json").write_text("stale")
    (rendered / ".complete").touch()
    (tmp_path / "plan.tsv").write_text("stale plan")
    (tmp_path / "new-task-definitions.tsv").write_text("api\tstale-arn\n")
    bash_env = tmp_path / "bash-env"
    # Stub all external AWS calls and fail the renderer after its first new file.
    bash_env.write_text(r'''
gh() { echo "unexpected gh: $*" >&2; return 99; }
authmux() {
  [[ "$*" != "exec -- aws sts get-caller-identity" ]] || return 0
  [[ "$1 $2 $3 $4" == "exec -- aws ecs" ]] || return 90
  case "$5" in
    describe-services) printf '%s\n' '{"failures":[],"services":[{"serviceName":"aiw-dedicated-api","taskDefinition":"api"},{"serviceName":"aiw-dedicated-worker","taskDefinition":"worker"},{"serviceName":"aiw-dedicated-app","taskDefinition":"app"}]}' ;;
    describe-task-definition) printf '{}\n' ;;
    *) return 91 ;;
  esac
}
uv() {
  [[ "$*" == *render_aws_deploy_templates.py* ]] || return 0
  mkdir -p "$AIW_FAST_LANE_WORK/rendered/ecs/task-definitions"
  for c in api worker app; do
    printf '{"containerDefinitions":[{"image":"fresh"}]}\n' >"$AIW_FAST_LANE_WORK/rendered/ecs/task-definitions/$c.json"
    [[ "$TEST_RENDER_FAIL" != 1 ]] || return 73
  done
}
''')
    env = {**os.environ, "BASH_ENV": str(bash_env), "AIW_FAST_LANE_WORK": str(tmp_path),
           "AIW_FAST_LANE_CAFFEINATED": "1", "TEST_RENDER_FAIL": "1"}
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    def run(stage):
        return subprocess.run(["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), stage, sha],
                              env=env, capture_output=True, text=True, timeout=5)

    result = run("render")
    assert result.returncode == 73, result.stdout + result.stderr
    assert "fresh" in (tasks / "api.json").read_text()
    assert not (tasks / "worker.json").exists()
    assert not (tasks / "app.json").exists()
    assert not (rendered / ".complete").exists()
    assert not (tmp_path / "plan.tsv").exists()
    assert not (tmp_path / "new-task-definitions.tsv").exists()
    for stage in ("plan", "register"):
        result = run(stage)
        assert result.returncode == 1
        assert "run render successfully" in result.stderr
    env["TEST_RENDER_FAIL"] = "0"
    result = run("render")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (rendered / ".complete").is_file()
    result = run("plan")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(("stage", "ci_status"), [
    ("reissue", "failure"), ("schema-one-shot-test", "success"), ("schema-one-shot-test", "failure"),
])
def test_manual_release_tags_untagged_prior_revision(tmp_path, stage, ci_status):
    deploy = tmp_path / "deploy/aws"
    deploy.mkdir(parents=True)
    (deploy / ".env").touch()
    (deploy / "one-shots").mkdir()
    (deploy / "one-shots/test.sql").write_text("SELECT 1;\n")
    result = subprocess.run(["bash", "-c", r'''
set -euo pipefail
uv() {
  [[ "$*" == "run python apps/api/scripts/release_gate_sha.py --release-sha $SHA" ]] || return 99
  printf '{"gate_sha":"%s","reason":"fixture"}\n' "$SHA"
}
gh() {
  printf '%s\n' "$6" >>"$WORK/ci-calls"
  local status=success
  if [[ "$6" == api-ci.yml ]]; then status="$CI_STATUS"; fi
  printf '[{"status":"completed","conclusion":"%s"}]\n' "$status"
}
aws() {
  printf '%s %s\n' "$1" "$2" >>"$WORK/aws-calls"
  case "$1 $2" in
    "ecs describe-task-definition")
      response='{"taskDefinition":{"family":"test","containerDefinitions":[{"name":"migrations","image":"old"}]},"tags":[]}'
      if [[ " $* " == *" --include TAGS "* ]]; then echo "$response"
      else jq 'del(.tags)' <<<"$response"; fi ;;
    "ecs register-task-definition")
      cp "$WORK/$( [[ "$STAGE" == reissue ]] && echo synthetic-staff-bootstrap || echo migrations-one-shot ).json" "$WORK/registered.json"
      echo '{"taskDefinition":{"taskDefinitionArn":"arn:test"}}' ;;
    "ecs run-task") echo '{"tasks":[{"taskArn":"arn:task"}]}' ;;
    "ecs wait") ;;
    "ecs describe-tasks") echo '{"tasks":[{"lastStatus":"STOPPED","containers":[{"name":"migrations","exitCode":0}]}]}' ;;
    "secretsmanager get-secret-value") echo 'synthetic-test-token' ;;
    *) return 98 ;;
  esac
}
source "$RELEASE_CHECKS"
source "$MANUAL_STAGES"
'''], cwd=tmp_path, env={**os.environ, "STAGE": stage, "WORK": str(tmp_path),
      "CI_STATUS": ci_status, "RELEASE_CHECKS": str(ROOT / "deploy/aws/release_checks.sh"),
      "MANUAL_STAGES": str(ROOT / "deploy/aws/release_manual_stages.sh"),
      "AWS_REGION": "us-east-1", "CLUSTER": "aiw-staging", "REGISTRY": "test",
      "SHA": "a" * 40, "AIW_PRIVATE_SUBNET_ID_1": "subnet-1", "AIW_PRIVATE_SUBNET_ID_2": "subnet-2",
      "AIW_API_SECURITY_GROUP_ID": "sg-test", "AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN": "arn:test"},
      capture_output=True, text=True, timeout=10)
    if stage != "reissue" and ci_status == "failure":
        assert result.returncode != 0, result.stdout
        assert "both workflows need a completed successful push run" in result.stderr
        assert not (tmp_path / "aws-calls").exists()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        registered = json.loads((tmp_path / "registered.json").read_text())
        assert registered["tags"] == [{"key": "project", "value": "aiw"},
                                      {"key": "environment", "value": "staging"}]
    if stage == "reissue":
        assert not (tmp_path / "ci-calls").exists()
    else:
        assert (tmp_path / "ci-calls").read_text().splitlines() == ["api-ci.yml", "secret-scan.yml"]


@pytest.mark.parametrize(("stage", "scenario", "counts"), [
    ("scale-batch", "ok", (13, 10, 3)),
    ("scale-rest", "ok", (2, 1, 1)),
    ("scale-batch", "budget", ()),
    ("scale-rest", "busy", ()),
    ("scale-batch", "unstable", (13, 10, 3)),
])
def test_scale_stages(tmp_path, stage, scenario, counts):
    result, actions = run_scale(_run_lane, tmp_path, stage, scenario)
    expected = ["stability", "budget" if stage == "scale-batch" else "open-work"]
    if stage == "scale-rest" and counts:
        expected.append("stability")
    for name, count in zip(("worker", "api", "app"), counts, strict=False):
        expected.append(f"aiw-dedicated-{name} {count}")
        if scenario == "ok":
            assert f"aiw-dedicated-{name} desired={count} running={count}" in result.stdout
    if counts:
        expected.append("wait")
    if scenario == "ok":
        expected.append("counts")
    assert actions == expected, result.stderr
    if scenario == "budget":
        assert "396 possible connections exceed 80% of 450 nominal connections" in result.stderr
    assert (result.returncode == 0) == (scenario == "ok"), result.stdout + result.stderr
