from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from test_prepush import checkout as checkout, events, invoke


def command(override=""):
    return [sys.executable, "-c", "import sys; sys.path.insert(0, 'apps/api/scripts'); "
            f"import prepush; import prepush_process; {override}raise SystemExit(prepush.main())"]


def test_caller_pytest_options_cannot_turn_tests_into_collection(checkout):
    root = Path(checkout[1]["PROBE_ROOT"])
    (root / "test_actual.py").write_text(
        "from pathlib import Path\n"
        "def test_body_runs():\n"
        f"    Path({str(root / 'body-ran')!r}).touch()\n"
    )
    result = invoke(checkout, PROBE_PYTEST="1", PYTEST_ADDOPTS="--collect-only",
                    PYTEST_PLUGINS="prepush_nonexistent_plugin")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "body-ran").exists()
    for record in events(checkout):
        assert "PYTEST_ADDOPTS" not in record["env"]
        assert "PYTEST_PLUGINS" not in record["env"]


def wait_for(path, process):
    deadline = time.monotonic() + 10
    while not path.exists() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert path.exists()
    return int(path.read_text())


@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT,
                                        "step_exception", "lane_exception"])
def test_interrupt_reaps_child_before_releasing_lock_and_prints_table(checkout, stop_signal):
    repo, env = checkout
    root = Path(env["PROBE_ROOT"])
    transcript = root / "interrupted.log"
    contender = None
    child_pid = parent_pid = None
    override = ""
    if stop_signal == "step_exception":
        override = '''
import subprocess
from pathlib import Path
poll = subprocess.Popen.poll
def fail_once(process):
    if process.args[-1] == 'npm run lint' and Path('../sleeping-child.pid').exists() and not getattr(process, '_failed', False):
        process._failed = True
        Path('../frontend-child.pid').write_text(str(process.pid))
        raise RuntimeError('synthetic frontend step failure')
    return poll(process)
subprocess.Popen.poll = fail_once
prepush_process.LANE_TIMEOUTS['backend'] = 5
'''
    elif stop_signal == "lane_exception":
        override = '''
import time
from pathlib import Path
run_lane = prepush.run_lane
def fail_lane(lane, *args, **kwargs):
    if lane == 'frontend':
        while not Path('../sleeping-child.pid').exists():
            time.sleep(0.01)
        raise RuntimeError('synthetic frontend lane failure')
    return run_lane(lane, *args, **kwargs)
prepush.run_lane = fail_lane
prepush_process.LANE_TIMEOUTS['backend'] = 5
'''
    with transcript.open("w") as output:
        process = subprocess.Popen(command(override), cwd=repo,
                                   env={**env, "PROBE_SLEEP": "make test", "PROBE_BARRIER": "1" if override else "0"},
                                   stdout=output, stderr=output)
        try:
            child_pid = wait_for(root / "sleeping-child.pid", process)
            parent_pid = wait_for(root / "sleeping-parent.pid", process)
            contender = subprocess.Popen([
                sys.executable, "-c",
                "import fcntl, os, sys; "
                "lock = open(sys.argv[1], 'a'); fcntl.flock(lock, fcntl.LOCK_EX); "
                "pid = int(sys.argv[2]); "
                "\ntry: os.kill(pid, 0)\nexcept ProcessLookupError: pass\nelse: sys.exit('child survived lock release')\n",
                str(Path(env["HOME"]) / ".cache/aiw/prepush.lock"), str(child_pid),
            ], stdout=output, stderr=output)
            if isinstance(stop_signal, int):
                os.kill(process.pid, stop_signal)
            assert process.wait(timeout=15) != 0
            assert contender.wait(timeout=10) == 0, transcript.read_text()
            text = transcript.read_text()
            lane = "backend" if isinstance(stop_signal, int) else "frontend"
            row = next(line for line in text.splitlines() if line.startswith(lane + " "))
            reason = signal.Signals(stop_signal).name if isinstance(stop_signal, int) else "RuntimeError"
            assert "FAIL" in row and reason in row
            if override:
                backend = next(line for line in text.splitlines() if line.startswith("backend "))
                assert "FAIL" in backend and "timeout" not in backend
            assert "Only CI:" in text
            if (root / "frontend-child.pid").exists():
                with pytest.raises(ProcessLookupError):
                    os.kill(int((root / "frontend-child.pid").read_text()), 0)
            for pid in (child_pid, parent_pid):
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if contender is not None and contender.poll() is None:
                contender.kill()
                contender.wait(timeout=5)
            for pid in (parent_pid, child_pid):
                if pid is not None:
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


@pytest.mark.parametrize("denied_signal", [None, 0, signal.SIGTERM, signal.SIGKILL])
def test_lane_timeout_kills_sleeping_group_and_fails(checkout, denied_signal):
    override = "prepush_process.LANE_TIMEOUTS['backend'] = 0.2; "
    if denied_signal is not None:
        override += f'''
import errno, os
killpg = os.killpg
def deny_group(pid, number):
    if number == {int(denied_signal)}:
        raise PermissionError(errno.EPERM, 'synthetic group signal denial')
    return killpg(pid, number)
os.killpg = deny_group
'''
    result = invoke(checkout, command=command(override),
                    PROBE_SLEEP="make test")
    assert result.returncode != 0
    row = next(line for line in result.stdout.splitlines() if line.startswith("backend "))
    assert "FAIL" in row and "timeout after 0.2 s" in row
    root = Path(checkout[1]["PROBE_ROOT"])
    for name in ("sleeping-parent.pid", "sleeping-child.pid"):
        with pytest.raises(ProcessLookupError):
            os.kill(int((root / name).read_text()), 0)


def test_lane_timeout_contract():
    from scripts.prepush_process import LANE_TIMEOUTS
    assert LANE_TIMEOUTS == {"light": 300, "frontend": 600, "backend": 900, "scoring": 600, "tenancy": 900}


def test_cleanup_accepts_a_native_zombie_only_group():
    from scripts.prepush_process import finish_group
    process = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = subprocess.check_output(["/bin/ps", "-o", "stat=", "-p", str(process.pid)], text=True).strip()
            if state.startswith("Z"):
                break
            time.sleep(0.01)
        assert state.startswith("Z")
        finish_group(process)
        assert process.returncode == 0
        with pytest.raises(ProcessLookupError):
            os.kill(process.pid, 0)
    finally:
        process.wait(timeout=5)


def test_denied_foreign_group_is_never_signalled_by_pid(monkeypatch):
    from scripts.prepush_process import group_exists, signal_group
    def denied(*args):
        raise PermissionError(1, "foreign group")
    monkeypatch.setattr(os, "killpg", denied)
    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: f"123 123 {os.geteuid() + 1} S\n")
    monkeypatch.setattr(os, "kill", lambda *args: pytest.fail("signalled a foreign process"))
    assert not group_exists(123)
    signal_group(123, signal.SIGTERM)
    signal_group(123, signal.SIGKILL)
