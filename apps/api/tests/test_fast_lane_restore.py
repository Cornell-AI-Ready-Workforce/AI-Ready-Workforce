import json
from pathlib import Path

import pytest

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account
from test_fast_lane_mutation_guards import planned_lane as planned_lane
from test_fast_lane_ship import SHA
from test_fast_lane_ship import lane as lane

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")

ARN = "arn:aws:ecs:us-east-1:123456789012:task-definition/aiw-dedicated-"


def _run(lane, stage):
    result = lane.run(stage)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _updates(calls):
    return [call[call.index("--task-definition") + 1] for call in calls if "update-service" in call]


def _roll(lane):
    _run(lane, "register")
    _run(lane, "roll")


def test_restore_uses_first_prior_revisions_and_waits_in_reverse_waves(planned_lane):
    _roll(planned_lane)
    with (planned_lane.work / "mutation-ledger.tsv").open("a") as ledger:
        ledger.write(f"aiw-dedicated-api\t{ARN}api:7\n")

    planned_lane.update(gate_pending=True)
    before = len(planned_lane.calls())
    result = _run(planned_lane, "restore")
    calls = planned_lane.calls()[before:]
    assert _updates(calls) == [f"{ARN}{component}:1" for component in ("app", "api", "worker")]
    assert not any(call[0] == "gh" for call in calls)
    aws = [call[4:] for call in calls if call[0] == "authmux"]
    assert aws[0] == ["sts", "get-caller-identity", "--output", "json"]
    ecs = [call for call in aws if call[0] == "ecs"]
    assert [call[1] for call in ecs] == [
        "describe-services", "update-service", "describe-services",
        "update-service", "update-service", "describe-services",
    ]
    assert ecs[2][ecs[2].index("--services") + 1:] == ["aiw-dedicated-app", "--output", "json"]
    for component in ("api", "app", "worker"):
        assert f"state=COMPLETED running=1/1 pending=0 revision={ARN}{component}:1" in result.stdout

    before = len(planned_lane.calls())
    result = _run(planned_lane, "restore")
    assert not _updates(planned_lane.calls()[before:])
    assert result.stdout.count("already at prior revision") == 3


def test_restore_skips_an_attempt_that_did_not_change_ecs(planned_lane):
    _run(planned_lane, "register")
    _run(planned_lane, "roll-app")
    planned_lane.update(fail="update-service")
    assert planned_lane.run("roll-api-worker").returncode == 42
    planned_lane.update(fail=None)

    before = len(planned_lane.calls())
    result = _run(planned_lane, "restore")
    assert f"aiw-dedicated-api already at prior revision {ARN}api:1" in result.stdout
    assert _updates(planned_lane.calls()[before:]) == [f"{ARN}app:1"]


def test_restore_refuses_all_changes_if_any_revision_is_foreign(planned_lane):
    _roll(planned_lane)
    planned_lane.update(live={"api": 2, "worker": 2, "app": 9})

    before = len(planned_lane.calls())
    result = planned_lane.run("restore")
    assert result.returncode != 0
    assert not _updates(planned_lane.calls()[before:])
    assert "aiw-dedicated-app" in result.stderr
    assert all(f"{ARN}app:{revision}" in result.stderr for revision in (1, 2, 9))


def test_restore_blocks_schema_changes(planned_lane):
    _roll(planned_lane)
    schema_path = "deploy/aws/one-shots/new.sql"
    planned_lane.update(schema_paths=[schema_path])

    before = len(planned_lane.calls())
    result = planned_lane.run("restore")
    assert result.returncode == 3
    assert not _updates(planned_lane.calls()[before:])
    assert schema_path in result.stderr
    assert "earlier code may not run on the new schema" in result.stderr
    assert "restore by hand" in result.stderr


@pytest.mark.parametrize("capture_exists", [True, False], ids=["different-revision", "missing-capture"])
def test_restore_refuses_when_latest_capture_does_not_match_ledger(planned_lane, capture_exists):
    _roll(planned_lane)
    plan = planned_lane.work / "plan.json"
    plan.write_text(json.dumps(json.loads(plan.read_text()) | {"deployed_api_sha": SHA}))
    capture = planned_lane.work / "prior-task-definitions.tsv"
    if capture_exists:
        capture.write_text(capture.read_text().replace(f"{ARN}api:1", f"{ARN}api:2"))
    else:
        capture.unlink()
    with Path(planned_lane.environment["BASH_ENV"]).open("a") as bash_env:
        bash_env.write('''
git() {
  if [[ "$1 ${2:-}" == "diff --name-only" && "$3" == "$SHA" && "$4" == "$SHA" ]]; then return 0; fi
  command git "$@"
}
''')

    before = len(planned_lane.calls())
    result = planned_lane.run("restore")
    assert result.returncode != 0, result.stdout
    assert not _updates(planned_lane.calls()[before:])
    assert "aiw-dedicated-api" in result.stderr
    assert f"{ARN}api:1" in result.stderr
    assert (f"{ARN}api:2" if capture_exists else "missing") in result.stderr
    assert result.stderr.rstrip().endswith("restore by hand")


def test_restore_does_not_start_backend_while_app_is_incomplete(planned_lane):
    _roll(planned_lane)
    planned_lane.update(rollout_state="IN_PROGRESS")

    before = len(planned_lane.calls())
    result = planned_lane.run("restore")
    assert result.returncode != 0
    assert "service rollout did not complete within 900 seconds" in result.stderr
    assert _updates(planned_lane.calls()[before:]) == [f"{ARN}app:1"]


def test_restore_stops_if_aws_login_is_expired(planned_lane):
    _roll(planned_lane)
    planned_lane.update(login_fail=True)

    before = len(planned_lane.calls())
    result = planned_lane.run("restore")
    assert result.returncode != 0
    assert "AWS browser login is missing or expired" in result.stderr
    assert not _updates(planned_lane.calls()[before:])
