"""Check failure paths before, during and after a service count change."""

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
    assert actions == ["stability", "budget", "aiw-dedicated-worker 13", "aiw-dedicated-api 10"]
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
