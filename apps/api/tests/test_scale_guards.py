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
