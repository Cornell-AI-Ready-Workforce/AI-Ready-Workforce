import json

import pytest

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account
from test_fast_lane_mutation_guards import planned_lane as planned_lane
from test_fast_lane_ship import lane as lane

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")


@pytest.mark.parametrize(("stage", "deploy_api", "deploy_app", "after_api", "waves"), [
    ("roll", True, True, False, ("api worker app",)),
    ("roll", True, True, True, ("api worker", "app")),
    ("roll", True, False, True, ("api worker",)),
    ("roll", False, True, True, ("app",)),
    ("roll", False, False, True, ()),
    ("roll-api-worker", True, True, True, ("api worker",)),
    ("roll-app", True, True, True, ("app",)),
])
def test_standalone_roll_order(planned_lane, stage, deploy_api, deploy_app, after_api, waves):
    work = planned_lane.work
    plan = work / "plan.json"
    plan.write_text(json.dumps(json.loads(plan.read_text()) | {
        "deploy_api_worker": deploy_api, "deploy_app": deploy_app, "roll_app_after_api": after_api,
    }))
    plan_rows = work / "plan.tsv"
    for component, selected in (("api", deploy_api), ("worker", deploy_api), ("app", deploy_app)):
        if not selected:
            plan_rows.write_text(plan_rows.read_text().replace(
                f"aiw-dedicated-{component}\troll\t", f"aiw-dedicated-{component}\tskip\t",
            ))
    result = planned_lane.run("register")
    assert result.returncode == 0, result.stdout + result.stderr
    before = len(planned_lane.calls())

    result = planned_lane.run(stage)
    assert result.returncode == 0, result.stdout + result.stderr

    actions = []
    for call in planned_lane.calls()[before:]:
        if call[0] == "gh":
            actions.append(f"gate {call[6]}")
        elif call[:5] == ["authmux", "exec", "--", "aws", "ecs"]:
            if call[5] == "update-service":
                component = call[call.index("--service") + 1].removeprefix("aiw-dedicated-")
                actions.append(f"update {component}")
            else:
                assert call[5] == "describe-services", call
                services = call[call.index("--services") + 1:call.index("--output")]
                components = " ".join(service.removeprefix("aiw-dedicated-") for service in services)
                actions.append(f"read {components}")

    # The first ECS read is the capture check, even when there are no rollout waves.
    targets = {"roll": "api worker app", "roll-api-worker": "api worker", "roll-app": "app"}
    assert actions[:3] == ["gate api-ci.yml", "gate secret-scan.yml", f"read {targets[stage]}"]
    assert actions[3:] == [
        action for wave in waves for action in [
            *(f"update {component}" for component in wave.split()), f"read {wave}",
        ]
    ]
    rolled = " ".join(waves).split()
    live = json.loads((work.parent / "state.json").read_text())["live"]
    assert live == {component: 2 if component in rolled else 1 for component in ("api", "worker", "app")}
