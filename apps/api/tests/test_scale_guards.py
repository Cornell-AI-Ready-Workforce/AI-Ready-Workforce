"""Check failure paths before, during and after a service count change."""

import fcntl
from pathlib import Path
import re

import pytest

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account
from scale_stage_stub import run_scale
from test_fast_lane_checks import _run_lane

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")


@pytest.mark.parametrize("stage", ["scale-batch", "scale-rest"])
@pytest.mark.parametrize("scenario", ["rolling", "pending", "short"])
def test_unstable_services_stop_before_budget_or_open_work(tmp_path, stage, scenario):
    result, actions = run_scale(_run_lane, tmp_path, stage, scenario)
    assert result.returncode != 0
    assert actions == ["stability"]
    assert "not stable" in result.stderr


@pytest.mark.parametrize("scenario", ["unknown", "lookup-failed"])
def test_unavailable_connection_limit_stops_all_updates(tmp_path, scenario):
    result, actions = run_scale(_run_lane, tmp_path, "scale-batch", scenario)
    assert result.returncode != 0
    assert actions == ["stability", "budget"]
    if scenario == "unknown":
        assert "no nominal connection limit for db.unknown" in result.stderr


def test_partial_update_lists_successes_and_stops(tmp_path):
    result, actions = run_scale(_run_lane, tmp_path, "scale-batch", "update-failed")
    assert result.returncode != 0
    assert changes(actions) == ["aiw-dedicated-worker 13", "aiw-dedicated-api 10"]
    assert "failed to update aiw-dedicated-api" in result.stderr
    assert "already updated: aiw-dedicated-worker" in result.stderr


@pytest.mark.parametrize(("scenario", "action"), [("busy", "open-work"), ("not-started", "not-started")])
def test_rest_read_failure_does_not_assume_activity(tmp_path, scenario, action):
    result, actions = run_scale(_run_lane, tmp_path, "scale-rest", scenario)
    assert result.returncode != 0
    assert actions == ["stability", action]
    assert "check did not pass or did not run" in result.stderr


@pytest.mark.parametrize("stage", ["scale-batch", "scale-rest", "scale-api-2"])
@pytest.mark.parametrize("scenario", ["limits-unreadable", "limits-malformed"])
def test_unreadable_autoscaling_limits_stop_all_updates(tmp_path, stage, scenario):
    result = run_scale(_run_lane, tmp_path, stage, scenario, require_actions=False)[0]
    assert result.returncode != 0
    assert "cannot read the autoscaling limits" in result.stderr
    assert not list(tmp_path.glob("aiw-dedicated-*"))


def changes(actions):
    """Limit changes and direct count changes, without the reads."""
    return [line for line in actions if line.startswith("aiw-")]


@pytest.mark.parametrize(("stage", "limits"), [
    ("scale-batch", ["worker limits 13-13", "api limits 10-10", "app limits 3-4"]),
    ("scale-rest", ["worker limits 2-4", "api limits 1-6", "app limits 1-4"]),
])
@pytest.mark.parametrize("scenario", ["autoscaled", "autoscaled-busy"])
def test_a_scale_stage_never_writes_the_count_of_an_autoscaled_service(tmp_path, stage, limits, scenario):
    result, actions = run_scale(_run_lane, tmp_path, stage, scenario)
    assert result.returncode == 0, result.stdout + result.stderr
    assert changes(actions) == ["aiw-dedicated-" + limit for limit in limits]


@pytest.mark.parametrize(("stage", "scenario", "change", "count"), [
    ("scale-api-2", "ok", "api 2", 2),
    ("scale-api-2", "autoscaled", "api limits 2-6", 2),
    ("scale-api-2", "autoscaled-busy", "api limits 2-6", 4),
    ("scale-api-8", "autoscaled", "api limits 8-8", 8),
    ("scale-app-2", "autoscaled", "app limits 2-4", 2),
    # A one-shot needs one worker and no second one, also when load had added more.
    ("scale-worker-1", "autoscaled-busy", "worker limits 1-1", 1),
])
def test_one_service_stage_sets_the_minimum(tmp_path, stage, scenario, change, count):
    result, actions = run_scale(_run_lane, tmp_path, stage, scenario)
    assert result.returncode == 0, result.stdout + result.stderr
    assert changes(actions) == ["aiw-dedicated-" + change]
    assert f"desired={count} running={count}" in result.stdout


@pytest.mark.parametrize("stage", ["scale-api-2", "scale-batch"])
def test_a_count_that_stays_outside_the_limits_fails_the_stage(tmp_path, stage):
    result, _actions = run_scale(_run_lane, tmp_path, stage, "autoscaled-stuck")
    assert result.returncode != 0
    assert "autoscaling did not move" in result.stderr
    assert "The new limits stay set" in result.stderr
    assert f"{stage} OK" not in result.stdout


@pytest.mark.parametrize("scenario", ["late-roll", "autoscaled-late-roll"])
def test_roll_during_open_work_blocks_capacity_changes(tmp_path, scenario):
    result, actions = run_scale(_run_lane, tmp_path, "scale-rest", scenario)
    assert result.returncode != 0
    assert actions == ["stability", "open-work", "stability"]
    assert "not stable" in result.stderr


@pytest.mark.parametrize("context", ["default", "admin"])
@pytest.mark.parametrize("problem", ["wrong", "missing"])
def test_scale_rest_requires_both_accounts(tmp_path, context, problem):
    result, actions = run_scale(_run_lane, tmp_path, "scale-rest", f"{problem}-{context}", require_actions=False)
    assert result.returncode != 0
    assert actions == ([] if context == "default" else ["stability"])
    assert "AIW_AWS_ACCOUNT_ID" in result.stderr


def test_above_rest_alarm_breaks_the_streak_on_a_missing_hour():
    staging = Path(__file__).resolve().parents[3] / "deploy/aws/terraform/staging"
    alarms = (staging / "alarms.tf").read_text()
    alarm = alarms.split('"ecs_above_rest" {', 1)[1].split("\n}", 1)[0]
    for key, value in {
        "expression": '"FILL(desired, 0)"', "id": '"desired"', "metric_name": '"DesiredTaskCount"',
        "stat": '"Minimum"', "period": "3600", "evaluation_periods": "12", "datapoints_to_alarm": "12",
        "threshold": "local.capacity.rest[each.key]", "comparison_operator": '"GreaterThanThreshold"',
        "return_data": "true",
    }.items():
        assert re.search(rf"(?m)^\s*{key}\s*=\s*{re.escape(value)}\s*$", alarm), key


@pytest.mark.parametrize("stage", ["scale-rest", "scale-batch"])
def test_api_roll_during_worker_wait_stops_after_worker(tmp_path, stage):
    result, actions = run_scale(_run_lane, tmp_path, stage, "autoscaled-worker-wait")
    assert result.returncode != 0
    assert len(changes(actions)) == 1
    assert changes(actions)[0].startswith("aiw-dedicated-worker limits ")
    assert "not stable" in result.stderr
    assert "already updated: aiw-dedicated-worker" in result.stderr


def test_scale_rest_accepts_both_accounts_with_text_cli_default(tmp_path, monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_OUTPUT", "text")
    result, actions = run_scale(_run_lane, tmp_path, "scale-rest", "ok", require_actions=False)
    assert result.returncode == 0, result.stderr
    assert "open-work" in actions


@pytest.mark.parametrize("stage", ["scale-batch", "scale-api-2", "roll", "roll-app", "restore"])
def test_a_second_mutating_stage_stops_before_any_service_call(tmp_path, stage):
    lock = tmp_path / ".cache/aiw-release/rollout.lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result, actions = run_scale(_run_lane, tmp_path, stage, "ok", require_actions=False)
    assert result.returncode != 0
    assert "cannot take the rollout lock" in result.stderr
    assert actions == []


def test_a_roll_from_elsewhere_during_the_stage_fails_it(tmp_path):
    result, _actions = run_scale(_run_lane, tmp_path, "scale-batch", "remote-roll")
    assert result.returncode != 0
    assert "a service revision changed during the stage" in result.stderr
    assert "scale-batch OK" not in result.stdout


@pytest.mark.parametrize("scenario,error,updates", [
    ("no-revision", "not stable", 0),
    ("revision-lost", "a service revision changed during the stage", 3),
])
def test_a_service_without_a_revision_never_passes(tmp_path, scenario, error, updates):
    result, actions = run_scale(_run_lane, tmp_path, "scale-batch", scenario)
    assert result.returncode != 0
    assert error in result.stderr
    assert len(changes(actions)) == updates
    assert "scale-batch OK" not in result.stdout
