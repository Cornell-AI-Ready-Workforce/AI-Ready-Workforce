import fcntl
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time

import pytest

from deploy_test_env import fake_fast_lane_account as fake_fast_lane_account

pytestmark = pytest.mark.usefixtures("fake_fast_lane_account")


ROOT = Path(__file__).resolve().parents[3]
SHA = "a" * 40
STAGES = ["login", "build", "push", "scan", "render", "plan", "schema", "gate", "register", "roll", "verify"]


@pytest.fixture
def lane(tmp_path):
    commands = tmp_path / "bin"
    commands.mkdir()
    (commands / "runtime").symlink_to(sys.executable)
    source = ROOT / "apps/api/tests/fixtures/fast_lane/ship_commands.py"
    for name in ("aws", "gh", "docker", "curl", "authmux", "git", "uv", "python"):
        script = commands / name
        script.write_text(f"#!{commands}/runtime\n" + source.read_text())
        script.chmod(0o755)
    state = {"sha": SHA, "published": [], "registered": [], "live": dict.fromkeys(("api", "worker", "app"), 1)}
    (tmp_path / "state.json").write_text(json.dumps(state))
    bash_env = tmp_path / "bash-env"
    # Simulate a delayed first wake, then honor requested sleeps at the deadline.
    bash_env.write_text('''unset SECONDS
SECONDS=0
sleep() {
  printf '%s\\n' "$1" >>"$SHIP_FIXTURES/sleeps"
  if (( SECONDS == 0 )); then SECONDS=1490; else SECONDS=$((SECONDS + $1)); fi
}
''')
    env = {**os.environ, "PATH": f"{commands}:{os.environ['PATH']}", "BASH_ENV": str(bash_env),
           "SHIP_FIXTURES": str(tmp_path), "SHIP_ROOT": str(ROOT), "HOME": str(tmp_path),
           "AIW_API_BASE_URL": "https://ship-api.example.test", "AIW_APP_BASE_URL": "https://ship-app.example.test",
           "AIW_FAST_LANE_CAFFEINATED": "1", "AIW_FAST_LANE_WORK": str(tmp_path / "work")}

    class Lane:
        work = tmp_path / "work"
        environment = env

        def update(self, **changes):
            current = json.loads((tmp_path / "state.json").read_text())
            current.update(changes)
            (tmp_path / "state.json").write_text(json.dumps(current))

        def calls(self):
            return [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text().splitlines()]

        def sleeps(self):
            return (tmp_path / "sleeps").read_text().splitlines()

        def near_deadline(self):
            bash_env.write_text('''unset SECONDS
SECONDS=0
sleep() { SECONDS=1499; }
''')

        def run(self, stage="ship", *, revision=SHA, deviations=None, timeout=30):
            command = ["bash", str(ROOT / "deploy/aws/release_fast_lane.sh"), stage, revision]
            variables = {**env, "AIW_FAST_LANE_WORK": str(self.work)}
            if deviations is not None:
                variables["AIW_FAST_LANE_ENV_DEVIATIONS"] = str(deviations)
            with subprocess.Popen(command, env=variables, cwd=ROOT, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, start_new_session=True) as process:
                try:
                    stdout, stderr = process.communicate(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                    raise
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)

    return Lane()


def test_ship_stage_order_logs_and_gate_polling(lane):
    lane.update(gate_pending_reads=2)
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.findall(r"ship: starting (\S+)", result.stdout) == STAGES
    for stage in STAGES:
        log = (lane.work / "logs" / f"{stage}.log").read_text()
        assert re.search(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ start", log)
        assert re.search(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ end .*exit=0", log)
    calls = lane.calls()
    assert [call for call in calls if call[0] == "gh"] == [
        ["gh", "run", "list", "--commit", "c" * 40, "--workflow", workflow,
         "--event", "push", "--json", "conclusion,status"]
        for _ in range(2) for workflow in ("api-ci.yml", "secret-scan.yml")
    ]
    assert [call[call.index("--service") + 1] for call in calls if "update-service" in call] == [
        "aiw-dedicated-api", "aiw-dedicated-worker", "aiw-dedicated-app"]


@pytest.mark.parametrize(("change", "stage", "code"), [
    ({"login_fail": True}, "login", 1), ({"fail": "push"}, "push", 42),
    ({"high": 1}, "scan", 1),
])
def test_ship_stops_at_first_failure_with_stage_and_exit_code(lane, change, stage, code):
    lane.update(**change)
    result = lane.run()
    assert result.returncode == code, result.stdout + result.stderr
    assert f"ship: {stage} failed (exit {code})" in result.stdout + result.stderr
    assert re.findall(r"ship: starting (\S+)", result.stdout) == STAGES[:STAGES.index(stage) + 1]
    assert f"exit={code}" in (lane.work / "logs" / f"{stage}.log").read_text()


def test_ship_gate_timeout_never_registers(lane):
    lane.update(gate_pending=True)
    result = lane.run()
    assert result.returncode == 124, result.stdout + result.stderr
    assert "25 minutes" in result.stdout and "c" * 40 in result.stdout
    assert lane.sleeps() == ["10", "10"]
    assert not any("register-task-definition" in call for call in lane.calls())


@pytest.mark.parametrize("path", ["apps/api/alembic/versions/new.py", "apps/api/app/models/session.py",
                                 "deploy/aws/one-shots/new.sql"])
def test_ship_schema_stop_names_paths_and_manual_recovery(lane, path):
    lane.update(schema_paths=[path])
    result = lane.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert path in result.stdout
    assert "one-shots" in result.stdout and "by hand" in result.stdout
    assert (lane.work / "plan.tsv").is_file()
    assert not any("register-task-definition" in call or "run-task" in call for call in lane.calls())


def test_ship_resume_confirms_completed_stages_and_rechecks_gates(lane):
    first = lane.run()
    assert first.returncode == 0, first.stdout + first.stderr
    before = len(lane.calls())
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr
    for stage in ("build", "push", "scan", "render", "plan", "register", "roll"):
        assert f"ship: skipping {stage} (confirmed)" in result.stdout
    calls = lane.calls()[before:]
    assert not any("buildx" in call or "register-task-definition" in call or "update-service" in call for call in calls)
    assert any("describe-images" in call for call in calls)
    assert any("describe-image-scan-findings" in call for call in calls)
    assert any("describe-task-definition" in call for call in calls)
    assert any("describe-services" in call for call in calls)
    assert any(call[0] == "gh" for call in calls)
    assert any(call[0] == "curl" for call in calls)


@pytest.mark.parametrize("when", ["before-register", "before-roll"])
def test_ship_refuses_stale_render_before_each_mutation(lane, when):
    if when == "before-register":
        lane.update(gate_pending=True)
        assert lane.run().returncode == 124
        lane.update(gate_pending=False, live={"api": 9, "worker": 1, "app": 1})
    else:
        lane.update(drift_after_register=True)
    result = lane.run()
    assert result.returncode != 0
    assert "run render and plan again" in result.stdout
    assert not any("update-service" in call for call in lane.calls())
    if when == "before-register":
        assert not any("register-task-definition" in call for call in lane.calls())


def test_ship_roll_stops_while_another_stage_holds_the_rollout_lock(lane):
    path = Path(lane.environment["HOME"]) / ".cache/aiw-release/rollout.lock"
    path.parent.mkdir(parents=True)
    with path.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = lane.run()
    assert result.returncode == 1, result.stdout + result.stderr
    assert "cannot take the rollout lock" in result.stdout
    assert "ship: roll failed (exit 1)" in result.stderr
    assert not any("update-service" in call for call in lane.calls())
    # The next run continues after the other stage ends.
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr


def test_ship_holds_the_rollout_lock_from_the_capture_check_through_the_rollout(lane):
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr
    states = [json.loads(line) for line in
              (Path(lane.environment["HOME"]) / "lock-states.jsonl").read_text().splitlines()]
    updates = [index for index, (operation, _held) in enumerate(states) if operation == "update-service"]
    during = states[updates[0] - 1:updates[-1] + 2]
    assert during[0][0] == during[-1][0] == "describe-services"
    assert all(held for _operation, held in during)
    assert states[0] == ["describe-services", False]


def test_ship_done_marker_without_local_confirmation_rebuilds(lane):
    lane.update(gate_pending=True)
    assert lane.run().returncode == 124
    (lane.work.parent / "aiw-api").unlink()
    result = lane.run()
    assert result.returncode == 124
    assert "ship: skipping build" not in result.stdout
    assert "ship: starting build" in result.stdout


def test_ship_done_markers_do_not_bypass_new_scan_findings_or_ecs_drift(lane):
    assert lane.run().returncode == 0
    lane.update(high=1)
    result = lane.run()
    assert result.returncode == 1
    assert "HIGH/CRITICAL" in result.stdout
    lane.update(high=0, live={"api": 9, "worker": 2, "app": 2})
    result = lane.run()
    assert result.returncode != 0
    assert "run render and plan again" in result.stdout


def test_ship_missing_ecr_image_invalidates_push_marker(lane):
    assert lane.run().returncode == 0
    lane.update(published=[])
    before = len(lane.calls())
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ship: skipping push" not in result.stdout
    assert len([call for call in lane.calls()[before:] if call[:2] == ["docker", "push"]]) == 2


def test_ship_incomplete_live_deployment_does_not_trust_roll_marker(lane):
    assert lane.run().returncode == 0
    lane.update(rollout_state="IN_PROGRESS")
    before = len(lane.calls())
    result = lane.run()
    assert result.returncode != 0
    assert "rollout is incomplete" in result.stdout
    assert "ship: skipping register" not in result.stdout
    assert not any("update-service" in call for call in lane.calls()[before:])


@pytest.mark.parametrize(("artifact", "stage"), [
    ("rendered/ecs/task-definitions/api.json", "render"), ("plan.json", "plan"),
])
def test_copied_work_folder_checks_its_own_artifacts(lane, artifact, stage):
    lane.update(gate_pending=True)
    assert lane.run().returncode == 124
    original = lane.work
    copied = original.with_name("copied-work")
    shutil.copytree(original, copied)
    before = (original / artifact).read_bytes()
    (copied / artifact).write_text("{}\n")
    lane.work = copied
    result = lane.run()
    assert result.returncode == 124, result.stdout + result.stderr
    assert f"ship: skipping {stage}" not in result.stdout
    assert (copied / artifact).read_bytes() == before
    assert (original / artifact).read_bytes() == before


def test_absolute_marker_paths_are_not_done(lane):
    lane.update(gate_pending=True)
    assert lane.run().returncode == 124
    marker = lane.work / "done/render"
    lines = []
    for line in marker.read_text().splitlines():
        if re.match(r"^[0-9a-f]{40}  ", line):
            checksum, path = line.split("  ", 1)
            line = f"{checksum}  {lane.work / path}"
        lines.append(line)
    marker.write_text("\n".join(lines) + "\n")
    result = lane.run()
    assert result.returncode == 124
    assert "ship: skipping render" not in result.stdout


@pytest.mark.parametrize("initial_declaration", [False, True])
def test_render_resume_requires_current_deviation_input(lane, tmp_path, initial_declaration):
    declaration = tmp_path / "deviations.json"
    declaration.write_text("[]\n")
    lane.update(gate_pending=True)
    assert lane.run(deviations=declaration if initial_declaration else None).returncode == 124
    declaration.write_text('[{"service":"worker","name":"EXTRA","action":"drop"}]\n')
    result = lane.run(deviations=declaration)
    assert result.returncode == 124
    assert "ship: skipping render" not in result.stdout
    assert "ship: skipping plan" not in result.stdout


def test_stale_study_render_cannot_roll_or_resume(lane):
    lane.update(gate_pending=True)
    assert lane.run().returncode == 124
    lane.environment["AIW_STUDY_ENTRY_RUN_ID"] = "22222222-2222-4333-8444-555555555555"
    result = lane.run("register")
    assert result.returncode == 1 and "study settings differ" in result.stderr
    assert lane.environment["AIW_STUDY_ENTRY_RUN_ID"] not in result.stderr
    result = lane.run()
    assert result.returncode == 124
    assert "ship: skipping render" not in result.stdout


def test_render_resume_requires_the_current_sign_on_setting(lane):
    lane.update(gate_pending=True)
    lane.environment["AIW_SSO_ENABLED"] = "true"
    assert lane.run().returncode == 124
    assert "ship: skipping render" in lane.run().stdout
    lane.environment["AIW_SSO_ENABLED"] = "false"
    result = lane.run()
    assert result.returncode == 124
    assert "ship: skipping render" not in result.stdout
    assert "ship: skipping plan" not in result.stdout


@pytest.mark.parametrize("stage", ["plan", "register", "roll", "roll-api-worker", "roll-app"])
@pytest.mark.parametrize(("rendered", "requested"), [("true", "false"), ("false", "true")])
def test_a_manual_stage_refuses_a_render_with_another_sign_on_setting(lane, stage, rendered, requested):
    lane.environment["AIW_SSO_ENABLED"] = rendered
    for ready in ("render", "plan", "register"):
        assert lane.run(ready).returncode == 0
    before = len(lane.calls())
    lane.environment["AIW_SSO_ENABLED"] = requested
    result = lane.run(stage)
    assert result.returncode == 1
    assert f"the render has AIW_SSO_ENABLED={rendered} but the setting is {requested}" in result.stderr
    changes = {"register-task-definition", "update-service"}
    assert not any(changes & set(call) for call in lane.calls()[before:])


def test_shared_work_folder_cannot_reuse_another_release_render(lane):
    lane.update(gate_pending=True)
    assert lane.run().returncode == 124
    other_sha = "d" * 40
    lane.update(sha=other_sha)
    result = lane.run(revision=other_sha)
    assert result.returncode == 124, result.stdout + result.stderr
    assert "ship: skipping render" not in result.stdout
    assert "ship: skipping plan" not in result.stdout
    for component in ("api", "worker", "app"):
        task = json.loads((lane.work / f"rendered/ecs/task-definitions/{component}.json").read_text())
        assert task["containerDefinitions"][0]["image"].endswith(f":{other_sha}")


@pytest.mark.parametrize("poll", ["slow", "hung"])
def test_gate_deadline_bounds_slow_and_hung_polls(lane, poll):
    lane.near_deadline()
    lane.update(gate_pending_reads=2, gate_delay=2 if poll == "slow" else 60)
    result = lane.run(timeout=8)
    assert result.returncode == 124, result.stdout + result.stderr
    assert "CI gate timeout after 25 minutes" in result.stdout
    assert len([call for call in lane.calls() if call[0] == "gh"]) >= 3
    assert not any("register-task-definition" in call for call in lane.calls())


@pytest.mark.parametrize("when", ["login", "after-gate"])
def test_ship_expired_login_preserves_authmux_error_and_hint(lane, when):
    lane.update(**({"login_fail": True} if when == "login" else {"expire_after_gate": True}))
    result = lane.run()
    assert result.returncode != 0
    assert "authmux: offline credentials expired" in result.stdout
    assert "AWS browser login is missing or expired" in result.stdout
    assert "Run authmux aws in a separate terminal" in result.stdout
    assert not any("register-task-definition" in call for call in lane.calls())


@pytest.mark.parametrize("keep_markers", [False, True])
def test_completed_roll_with_replaced_task_resumes_to_verify(lane, keep_markers):
    assert lane.run().returncode == 0
    lane.update(failed_tasks=1)
    if not keep_markers:
        for stage in ("register", "roll"):
            (lane.work / f"done/{stage}").unlink()
    before = len(lane.calls())
    result = lane.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "this release is already rolled; run verify" in result.stdout
    assert "live service revisions changed" not in result.stdout
    calls = lane.calls()[before:]
    assert len([call for call in calls if call[0] == "curl"]) == 2
    assert not any("register-task-definition" in call or "update-service" in call for call in calls)


def test_gate_rejects_success_observed_after_deadline(lane, monkeypatch):
    run = runpy.run_path(str(ROOT / "deploy/aws/release_gate_timeout.py"))["run_bounded"]
    for key, value in lane.environment.items():
        monkeypatch.setenv(key, value)
    ticks = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    assert run(1.0, ["gh", "run", "list", "--commit", "c" * 40, "--workflow", "api-ci.yml",
                     "--event", "push", "--json", "conclusion,status"]) == 124
