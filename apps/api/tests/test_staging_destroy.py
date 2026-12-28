"""The staging destroy guard must run before any change to the stack."""

import json
import os
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = "aiw-staging-postgres-final"


def run_destroy(tmp_path, *, protection="False", state="safe", approval="yes\n"):
    log = tmp_path / "calls"
    aws = tmp_path / "aws"
    aws.write_text("""#!/bin/bash
echo "$3 $4" >> "$CALLS"
case "$3 $4" in
    "sts assume-role") echo 'key secret token' ;;
    "sts get-caller-identity") echo 123456789012 ;;
    "rds describe-db-instances")
        [[ "$*" == *"--db-instance-identifier aiw-staging-postgres "* ]] || exit 98
        [[ "$*" == *"--query DBInstances[0].DeletionProtection --output text"* ]] || exit 98
        [[ "$PROTECTION" != lookup-error ]] || exit 254
        echo "$PROTECTION" ;;
    "scheduler get-schedule") [[ "$STATE_CASE" != safe ]] || exit 99 ;;
    "scheduler delete-schedule"|"ecs wait"|"ecs update-service"|"ecs list-tasks") ;;
    "application-autoscaling describe-scalable-targets") echo 1 ;;
    "application-autoscaling deregister-scalable-target") ;;
    "ecs describe-services") echo ACTIVE ;;
    *) exit 99 ;;
esac
""")
    aws.chmod(0o755)
    values = {"skip_final_snapshot": state == "skip", "final_snapshot_identifier": SNAPSHOT}
    if state == "wrong-name":
        values["final_snapshot_identifier"] = "another-snapshot"
    if state == "missing-setting":
        del values["skip_final_snapshot"]
    resources = [{"address": "aws_db_instance.other", "values": {
        "skip_final_snapshot": False, "final_snapshot_identifier": SNAPSHOT,
    }}]
    if state != "missing-instance":
        resources.append({"address": "aws_db_instance.main", "values": values})
    terraform = tmp_path / "terraform"
    terraform.write_text("""#!/bin/bash
echo "terraform $2" >> "$CALLS"
[[ "$1" == "-chdir=$STAGING_DIR" ]] || exit 98
case "$2" in
    init)
        [[ "$3" == "-backend-config=$AWS_STAGING_BACKEND_CONFIG" ]] || exit 98
        [[ "$STATE_CASE" != init-error ]] || exit 1 ;;
    plan)
        [[ " $* " == *" -destroy "* && " $* " == *" -target=aws_db_instance.main "* ]] || exit 98
        [[ " $* " == *" -var-file=$AWS_STAGING_TFVARS_FILE "* ]] || exit 98
        for arg in "$@"; do
            case "$arg" in -out=*) plan="${arg#-out=}" ;; esac
        done
        echo "$plan" > "$STAGING_DIR/path"
        echo saved > "$plan" || exit 98
        [[ "$(ls -l "$plan" | cut -c1-10)" == -rw------- ]] || exit 98
        [[ "$STATE_CASE" != plan-error ]] || exit 1 ;;
    show)
        [[ "$3" == "-json" ]] || exit 98
        if [[ $# == 4 ]]; then
            [[ "$4" == "$(cat "$STAGING_DIR/path")" && "$(cat "$4")" == saved ]] || exit 98
            echo "$PLAN_JSON"
            [[ "$STATE_CASE" != show-error ]] || exit 1
        else
            echo "$STATE_JSON"
            [[ "$STATE_CASE" != read-error ]] || exit 1
        fi ;;
    apply)
        [[ "$3" == "$(cat "$STAGING_DIR/path")" && "$(cat "$3")" == saved ]] || exit 98
        [[ "$STATE_CASE" != stale ]] || exit 1 ;;
    *) exit 99 ;;
esac
""")
    sleep = tmp_path / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n")
    sleep.chmod(0o755)
    terraform.chmod(0o755)
    applied = {"values": {"root_module": {"resources": resources}}, "sensitive_marker": "synthetic-private-value"}
    prior = json.loads(json.dumps(applied))
    db = prior["values"]["root_module"]["resources"][-1]["values"]
    if state != "unknown-protection":
        db["deletion_protection"] = state == "protected"
    if state == "changed":
        db["skip_final_snapshot"] = True
    if state == "renamed":
        db["final_snapshot_identifier"] = "other"
    result = subprocess.run(
        ["make", "staging-destroy", "AWS_STAGING_ACCOUNT_ID=123456789012",
         "AWS_STAGING_DEPLOYMENT_ROLE_ARN=fixture", f"AWS_STAGING_BACKEND_CONFIG={aws}",
         f"AWS_STAGING_TFVARS_FILE={aws}", f"AWS_STAGING_TERRAFORM_DIR={tmp_path}"],
        cwd=ROOT, input=approval, capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALLS": str(log),
             "CONFIRM_STAGING_DESTROY": "aiw-staging", "PROTECTION": protection,
             "STAGING_DIR": str(tmp_path), "STATE_CASE": state,
             "STATE_JSON": json.dumps(applied), "PLAN_JSON": json.dumps({"prior_state": prior})},
    )
    path = tmp_path / "path"
    if path.exists():
        assert Path(path.read_text().strip()).is_absolute()
        assert not Path(path.read_text().strip()).exists()
    if state != "complete":
        assert result.returncode != 0
    assert "synthetic-private-value" not in result.stdout + result.stderr
    return result, log.read_text().splitlines()


@pytest.mark.parametrize("protection", ["True", "None", "lookup-error"])
def test_destroy_checks_protection_before_schedules_or_services(tmp_path, protection):
    result, actions = run_destroy(tmp_path, protection=protection)
    assert "deletion protection" in result.stderr
    assert SNAPSHOT in result.stderr
    assert actions == ["sts assume-role", "sts get-caller-identity", "rds describe-db-instances"]


@pytest.mark.parametrize("state", [
    "skip", "wrong-name", "missing-setting", "missing-instance", "init-error", "read-error", "safe",
])
def test_destroy_requires_snapshot_in_applied_state(tmp_path, state):
    result, actions = run_destroy(tmp_path, state=state)
    expected = ["sts assume-role", "sts get-caller-identity", "rds describe-db-instances", "terraform init"]
    if state != "init-error":
        expected.append("terraform show")
    if state == "safe":
        expected.append("scheduler get-schedule")
    else:
        assert "aws_db_instance.main" in result.stderr
        assert SNAPSHOT in result.stderr
    assert actions == expected, result.stderr


@pytest.mark.parametrize("state", [
    "complete", "changed", "renamed", "protected", "unknown-protection", "plan-error", "show-error", "stale",
])
def test_destroy_applies_only_the_checked_plan_after_three_empty_scans(tmp_path, state):
    result, actions = run_destroy(tmp_path, state=state)
    assert actions.count("ecs update-service") == 3
    assert actions.count("ecs list-tasks") == 3, result.stderr
    expected = ["terraform plan"]
    if state != "plan-error":
        expected.append("terraform show")
    if state in ("complete", "stale"):
        expected.append("terraform apply")
        assert "yes" in result.stderr
    assert actions[actions.index("ecs list-tasks") + 3:] == expected, result.stderr
    assert (result.returncode == 0) == (state == "complete"), result.stderr


@pytest.mark.parametrize("approval", ["no\n", " yes\n", "", "yes"])
def test_destroy_requires_exact_readable_approval(tmp_path, approval):
    result, actions = run_destroy(tmp_path, state="declined", approval=approval)
    assert actions[-2:] == ["terraform plan", "terraform show"]
    assert "yes" in result.stderr


def test_destroy_plan_path_is_absolute_with_a_relative_tmpdir(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", ".")
    result, actions = run_destroy(tmp_path, state="complete")
    assert result.returncode == 0, result.stderr
    assert actions[-1] == "terraform apply"


def test_deployment_role_can_create_and_tag_only_the_named_final_snapshot():
    policy = (ROOT / "deploy/aws/terraform/bootstrap/deployment-data.tf").read_text()
    statement, = [block for block in re.findall(r"(?ms)^  statement\s*\{(.*?)^  \}", policy)
                  if '"rds:CreateDBSnapshot"' in block]
    assert '"rds:AddTagsToResource"' in statement
    prefix = "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:"
    resources = re.search(r"resources\s*=\s*\[(.*?)\]", statement, re.S)
    assert resources
    assert set(re.findall(r'"([^"]+)"', resources[1])) == {
        prefix + "db:aiw-staging-postgres", prefix + "snapshot:" + SNAPSHOT,
    }


@pytest.mark.parametrize(("registered", "code", "calls"), [
    ("1", 0, ["describe-scalable-targets", "deregister-scalable-target", "update-service"]),
    ("0", 0, ["describe-scalable-targets", "update-service"]),
    ("error", 2, ["describe-scalable-targets"]),
])
def test_destroy_stops_autoscaling_before_the_count_goes_to_zero(tmp_path, registered, code, calls):
    result = subprocess.run(["bash", "-c", r'''
source deploy/aws/staging_destroy_checks.sh
assumed_aws() {
  echo "$2" >>"$CALLS"
  case "$2" in
    update-service) [[ "$*" == *"--cluster aiw-staging --service aiw-dedicated-api --desired-count 0" ]] || return 98 ;;
    *) [[ "$*" == *"service/aiw-staging/aiw-dedicated-api"* ]] || return 98 ;;
  esac
  if [[ "$2" == describe-scalable-targets ]]; then [[ "$REGISTERED" != error ]] || return 254; echo "$REGISTERED"; fi
}
scale_service_to_zero aiw-staging aiw-dedicated-api
'''], cwd=ROOT, env={**os.environ, "CALLS": str(tmp_path / "calls"), "REGISTERED": registered}, timeout=10)
    assert result.returncode == code
    assert (tmp_path / "calls").read_text().split() == calls
