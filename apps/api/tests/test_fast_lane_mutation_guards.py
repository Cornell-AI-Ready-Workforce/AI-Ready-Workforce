from pathlib import Path

import pytest

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account
from test_fast_lane_ship import lane as lane

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")

ROLL_STAGES = ("roll", "roll-api-worker", "roll-app")


@pytest.fixture
def planned_lane(lane):
    for stage in ("render", "plan"):
        result = lane.run(stage)
        assert result.returncode == 0, result.stdout + result.stderr
    return lane


@pytest.mark.parametrize("stage", ("register", *ROLL_STAGES))
def test_standalone_mutations_stop_on_red_ci(planned_lane, stage):
    if stage != "register":
        result = planned_lane.run("register")
        assert result.returncode == 0, result.stdout + result.stderr

    before = len(planned_lane.calls())
    with Path(planned_lane.environment["BASH_ENV"]).open("a") as bash_env:
        bash_env.write('''
gh() {
  if [[ "$6" == api-ci.yml ]]; then
    printf '[{"status":"completed","conclusion":"failure"}]\\n'
  else
    printf '[{"status":"completed","conclusion":"success"}]\\n'
  fi
}
''')
    result = planned_lane.run(stage)
    assert result.returncode != 0
    assert "both workflows need a completed successful push run" in result.stderr
    assert not any(
        "register-task-definition" in call or "update-service" in call
        for call in planned_lane.calls()[before:]
    )


@pytest.mark.parametrize(("stage", "drift"), [
    ("roll", "app"), ("roll-api-worker", "worker"), ("roll-app", "app"),
])
def test_standalone_roll_preflights_all_targeted_revisions(planned_lane, stage, drift):
    result = planned_lane.run("register")
    assert result.returncode == 0, result.stdout + result.stderr
    planned_lane.update(live={"api": 1, "worker": 1, "app": 1} | {drift: 9})

    result = planned_lane.run(stage)
    assert result.returncode != 0
    arn = f"arn:aws:ecs:us-east-1:123456789012:task-definition/aiw-dedicated-{drift}"
    assert all(f"{arn}:{revision}" in result.stderr for revision in (1, 2, 9))
    assert "run render and plan again" in result.stderr
    assert not any("update-service" in call for call in planned_lane.calls())


@pytest.mark.parametrize("api_revision", [1, 2], ids=["untouched", "partial-roll"])
def test_prompt_only_roll_accepts_capture_or_registered_revision(planned_lane, api_revision):
    work = planned_lane.work
    plan = work / "plan.tsv"
    plan.write_text(plan.read_text().replace("aiw-dedicated-app\troll", "aiw-dedicated-app\tskip"))
    result = planned_lane.run("register")
    assert result.returncode == 0, result.stdout + result.stderr
    planned_lane.update(live={"api": api_revision, "worker": 1, "app": 1})

    result = planned_lane.run("roll-api-worker")
    assert result.returncode == 0, result.stdout + result.stderr
    updates = [
        call[call.index("--service") + 1] for call in planned_lane.calls() if "update-service" in call
    ]
    assert updates == ["aiw-dedicated-api", "aiw-dedicated-worker"]
