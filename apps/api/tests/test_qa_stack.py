import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[3]


def _with_default_sigint(argv: list[str]) -> list[str]:
    # A CI launcher can pass SIGINT as SIG_IGN, which bash cannot trap.
    # Reset SIGINT before exec so the wrapper keeps its PID and handles interrupts.
    return [
        sys.executable, "-c",
        "import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp(sys.argv[1], sys.argv[1:])",
        *argv,
    ]


@pytest.mark.parametrize(
    ("failure", "stop_signal", "dev_lock", "occupied_port"),
    [("", None, "absent", None), ("collector", None, "absent", None), ("stack", None, "absent", None),
     ("", signal.SIGTERM, "absent", None), ("", signal.SIGINT, "absent", None),
     ("", None, "live", None), ("", None, "stale", None), ("", None, "malformed", None),
     ("", None, "unreadable", None), ("", None, "absent", 8881), ("", None, "absent", 3024)],
    ids=["success", "collector-failure", "stack-failure", "term", "int",
         "live-dev-lock", "stale-dev-lock", "malformed-dev-lock", "unreadable-dev-lock",
         "occupied-api-port", "occupied-frontend-port"],
)
def test_e2e_wrapper_stops_collector_and_stack(tmp_path, failure, stop_signal, dev_lock, occupied_port):
    support = tmp_path / "apps/app/tests/support"
    support.mkdir(parents=True)
    wrapper = support / "e2e_stack.sh"
    wrapper.write_text((ROOT / "apps/app/tests/support/e2e_stack.sh").read_text())
    scripts = tmp_path / "apps/api/scripts"
    scripts.mkdir(parents=True)
    (scripts / "qa_stack.sh").write_text('exec "$PROBE_PYTHON" "$PROBE_ROOT/bin/uv" stack\n')
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    probe = bin_dir / "uv"
    probe.write_text(f"#!{Path(sys.executable).resolve()}\n" + '''
import os, pathlib, signal, sys, time
root = pathlib.Path(os.environ["PROBE_ROOT"])
stage = "stack" if sys.argv[1:] == ["stack"] else "collector"
if stage == "collector":
    assert sys.argv[1:] == ["run", "python", "apps/app/tests/support/otlp_collector.py", "--port", "4319"]
pid_file = root / f"{stage}.pid"
pending = pid_file.with_suffix(".pending")
with pending.open("w") as stream:
    # Expose the create/write window that a loaded CI host can stretch.
    if stage == "stack" and os.environ["PROBE_WAIT"] == "1":
        time.sleep(0.1)
    stream.write(str(os.getpid()))
pending.replace(pid_file)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
if os.environ["PROBE_FAILURE"] == stage:
    sys.exit(23)
if stage == "collector":
    time.sleep(0.1)
    (root / "collector-ready").touch()
else:
    assert (root / "collector-ready").exists()
time.sleep(300 if stage == "collector" or os.environ["PROBE_WAIT"] == "1" else 0.1)
''')
    probe.chmod(0o755)
    for name, body in (("lsof", '''
if [ "$1" = "-tiTCP:$PROBE_OCCUPIED_PORT" ]; then
  echo "$PROBE_PORT_OWNER_PID"
  exit 0
fi
exit 1
'''), ("curl", 'test -f "$PROBE_ROOT/collector-ready"')):
        stub = bin_dir / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    env = {
        **os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PROBE_ROOT": str(tmp_path), "PROBE_PYTHON": str(Path(sys.executable).resolve()),
        "PROBE_FAILURE": failure, "PROBE_WAIT": "1" if stop_signal else "0",
        "PROBE_OCCUPIED_PORT": str(occupied_port) if occupied_port is not None else "",
    }
    env.pop("PORT", None)
    env.pop("FRONTEND_PORT", None)
    dev_dir = tmp_path / "apps/app/.next/dev"
    dev_dir.mkdir(parents=True)
    sentinel = dev_dir / "cache-sentinel"
    sentinel.write_text("owned cache")
    lock = dev_dir / "lock"
    owner = None
    if dev_lock in {"live", "stale"} or occupied_port is not None:
        owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        if dev_lock == "stale":
            owner.terminate()
            owner.wait(timeout=5)
        if dev_lock in {"live", "stale"}:
            lock.write_text(json.dumps({"pid": owner.pid, "port": 3000}))
        env["PROBE_PORT_OWNER_PID"] = str(owner.pid)
    elif dev_lock == "malformed":
        lock.write_text("not JSON: synthetic-private-marker")
    elif dev_lock == "unreadable":
        lock.symlink_to(dev_dir / "missing-lock")
    blocked = dev_lock in {"live", "malformed", "unreadable"} or occupied_port is not None
    with (tmp_path / "wrapper.log").open("w") as log:
        process = subprocess.Popen(_with_default_sigint(["/bin/bash", str(wrapper)]), env=env, stdout=log, stderr=log,
                                   start_new_session=True)
        try:
            if stop_signal:
                deadline = time.monotonic() + 5
                while not (tmp_path / "stack.pid").exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert (tmp_path / "stack.pid").exists(), (tmp_path / "wrapper.log").read_text()
                os.kill(process.pid, stop_signal)
            assert process.wait(timeout=10) == (1 if blocked else 128 + stop_signal if stop_signal else 23 if failure else 0)
            assert sentinel.exists() == blocked
            assert (tmp_path / "collector.pid").exists() == (not blocked)
            assert (tmp_path / "stack.pid").exists() == (not blocked and failure != "collector")
            if blocked:
                assert sentinel.read_text() == "owned cache"
                output = (tmp_path / "wrapper.log").read_text()
                if occupied_port is not None:
                    assert f"port :{occupied_port} is already in use" in output
                else:
                    assert "Next development" in output
                assert "synthetic-private-marker" not in output
                if dev_lock == "live" or occupied_port is not None:
                    assert owner.poll() is None
                    os.kill(owner.pid, 0)
            for path in tmp_path.glob("*.pid"):
                with pytest.raises(ProcessLookupError):
                    os.kill(int(path.read_text()), 0)
        finally:
            for path in tmp_path.glob("*.pid"):
                try:
                    os.kill(int(path.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
            if owner is not None and owner.poll() is None:
                owner.terminate()
                owner.wait(timeout=5)


@pytest.mark.parametrize(("script_name", "probe_name"), [("qa_stack.sh", "make"), ("demo_stack.sh", "uv")])
@pytest.mark.parametrize("emails", [None, "", '["operator@example.test"]'])
def test_local_stack_exports_the_operator_allowlist_and_its_domain(tmp_path, script_name, probe_name, emails):
    script = tmp_path / "apps/api/scripts" / script_name
    script.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "apps/api/scripts" / script_name, script)
    manifest = tmp_path / "manifest.yaml"
    manifest.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    probe = bin_dir / probe_name
    probe.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$AIW_PLATFORM_OPERATOR_EMAILS" "$AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"\nexit 23\n'
    )
    probe.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AIW_QA_FAMILY_MANIFEST": str(manifest),
        "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN": "example.test",
    }
    if emails is not None:
        env["AIW_PLATFORM_OPERATOR_EMAILS"] = emails
    result = subprocess.run(
        ["/bin/bash", str(script)], env=env, cwd=tmp_path,
        capture_output=True, text=True, timeout=5, start_new_session=True,
    )
    assert result.returncode == 23, result.stderr
    assert result.stdout.splitlines() == (
        [emails, "example.test"] if emails else ['["ops-qa@cornell.edu"]', "cornell.edu"]
    )


@pytest.mark.parametrize("manifest", [None, "missing-override.yaml"])
def test_missing_pilot_manifest_stops_before_database_setup(tmp_path, manifest):
    script = tmp_path / "apps/api/scripts/qa_stack.sh"
    script.parent.mkdir(parents=True)
    script.write_text((ROOT / "apps/api/scripts/qa_stack.sh").read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    make = bin_dir / "make"
    make.write_text('#!/bin/sh\necho "unexpected database setup"\nexit 99\n')
    make.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    env.pop("AIW_QA_FAMILY_MANIFEST", None)
    if manifest:
        env["AIW_QA_FAMILY_MANIFEST"] = manifest
    result = subprocess.run(["/bin/bash", str(script)], env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 1
    assert result.stdout == ""
    assert len(result.stderr.splitlines()) == 1
    assert "AIW_QA_FAMILY_MANIFEST" in result.stderr
    assert "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml" in result.stderr
    assert "examples/assessments/mint-manifests/generator-smoke/manifest.yaml" in result.stderr
    assert "Other pilot packs are private" in result.stderr
    if manifest:
        assert manifest in result.stderr


@pytest.mark.parametrize(
    ("failure", "stop_signal", "launch"),
    [("", signal.SIGTERM, "direct"), ("", signal.SIGKILL, "direct"),
     ("", signal.SIGINT, "make"), ("health", None, "make"),
     ("bootstrap", None, "make"), ("migration", None, "make"),
     ("", signal.SIGTERM, "shared")],
    ids=["term-group", "kill-group", "make-int", "health-failure", "bootstrap-failure", "migration-failure",
         "term-pid-shared-group"],
)
def test_stack_orders_readiness_and_stops_descendants(tmp_path, failure, stop_signal, launch):
    scripts = tmp_path / "apps/api/scripts"
    scripts.mkdir(parents=True)
    (scripts.parent / ".env").write_text("AIW_OBJECT_STORAGE_BACKEND=disabled\nAIW_OBJECT_STORAGE_LOCAL_ROOT=/unused\n")
    (tmp_path / "apps/app").mkdir()
    for name in ("qa_stack.sh", "qa_db_up.sh", "demo_stack.sh", "Makefile.prepush"):
        (scripts / name).write_text((ROOT / "apps/api/scripts" / name).read_text())
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    manifest = tmp_path / "manifest.yaml"
    manifest.touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(f"#!{Path(sys.executable).resolve()}\n" + '''
import os, pathlib, subprocess, sys, time
root = pathlib.Path(os.environ["PROBE_ROOT"])
args = " ".join(sys.argv[1:])
stage = ("health" if "wait_worker_ready.py" in args else
         "bootstrap" if "qa_fixtures.py" in args else
         "migration" if "guard_postgres_migration_target.py" in args else
         "frontend" if args == "frontend" else None)
if stage:
    with (root / "stages").open("a") as stream:
        stream.write(stage + "\\n")
    if stage == "health":
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (root / "pids").exists() and len((root / "pids").read_text().splitlines()) == 2:
                break
            time.sleep(0.01)
    if os.environ["PROBE_FAILURE"] == stage:
        sys.exit(23)
if "uvicorn" in args or "app.workers.main" in args or stage == "frontend":
    service = "api" if "uvicorn" in args else "worker" if "app.workers.main" in args else "frontend"
    if service != "frontend":
        assert os.environ["AIW_OBJECT_STORAGE_BACKEND"] == "local"
        assert os.environ["AIW_OBJECT_STORAGE_LOCAL_ROOT"] == str(root / ".local/object-storage")
    child_code = "import os, signal, time; "
    if os.environ["PROBE_IGNORE_TERM"] == "1":
        child_code += "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    child_code += "print('ready', flush=True); time.sleep(300)"
    child = subprocess.Popen([sys.executable, "-c", child_code], stdout=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "ready"
    child.stdout.close()
    with (root / "pids").open("a") as stream:
        stream.write(f"{os.getpid()} {child.pid}\\n")
    time.sleep(300)
''')
    uv.chmod(0o755)
    for name, body in (("npm", "exec uv frontend"), ("docker", "exit 0")):
        stub = bin_dir / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    env = {
        **os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PROBE_ROOT": str(tmp_path), "PROBE_FAILURE": failure,
        "PROBE_IGNORE_TERM": "1" if stop_signal == signal.SIGTERM else "0",
        "AIW_QA_FAMILY_MANIFEST": str(manifest), "FRONTEND_MODE": "dev",
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "PORT": "65421", "FRONTEND_PORT": "65422", "TMPDIR": str(tmp_path),
    }
    env.pop("AIW_OBJECT_STORAGE_BACKEND", None)
    env.pop("AIW_OBJECT_STORAGE_LOCAL_ROOT", None)
    command = ["make", "qa-stack"] if launch == "make" else ["/bin/bash", str(scripts / "qa_stack.sh")]
    if launch == "shared":
        # Isolate the test shell, but let the stack and unrelated job share its group.
        command = ["/bin/bash", "-c", '''
trap 'echo TERM >> shell-signals' TERM
trap 'echo INT >> shell-signals' INT
sleep 300 &
echo "$!" > sibling.pid
bash "$1" &
echo "$!" > stack.pid
wait "$!"
exit "$?"
''', "shared-stack-test", str(scripts / "qa_stack.sh")]
    pids_file = tmp_path / "pids"
    with (tmp_path / "stack.log").open("w") as log:
        process = subprocess.Popen(_with_default_sigint(command), cwd=tmp_path, env=env, stdout=log, stderr=log, start_new_session=True)
        try:
            deadline = time.monotonic() + 15
            while process.poll() is None and time.monotonic() < deadline:
                if stop_signal and pids_file.exists() and len(pids_file.read_text().splitlines()) == 3:
                    if launch == "shared":
                        stack_pid = int((tmp_path / "stack.pid").read_text())
                        sibling_pid = int((tmp_path / "sibling.pid").read_text())
                        assert stack_pid != process.pid
                        assert os.getpgid(stack_pid) == os.getpgid(sibling_pid) == process.pid
                        os.kill(stack_pid, stop_signal)
                    else:
                        os.killpg(process.pid, stop_signal)
                    break
                time.sleep(0.05)
            result = process.wait(timeout=10)
            exit_status = result if result >= 0 else 128 - result
            assert exit_status == (128 + stop_signal if stop_signal else 2)
            if launch == "shared":
                assert not (tmp_path / "shell-signals").exists(), "Stack signalled its parent shell"
                os.kill(sibling_pid, 0)
            stages = (tmp_path / "stages").read_text().splitlines()
            assert stages == {
                "": ["migration", "health", "bootstrap", "frontend"],
                "health": ["migration", "health"], "bootstrap": ["migration", "health", "bootstrap"],
                "migration": ["migration"],
            }[failure]
            pids = pids_file.read_text().split() if pids_file.exists() else []
            deadline = time.monotonic() + 5
            for pid in pids:
                while time.monotonic() < deadline:
                    try:
                        os.kill(int(pid), 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail(f"Child process {pid} survived {failure or stop_signal}")
            logs = list(tmp_path.glob("aiw-demo-stack.*"))
            assert bool(logs) == bool(failure in {"health", "bootstrap"} or stop_signal == signal.SIGKILL)
            if failure in {"health", "bootstrap"}:
                assert str(logs[0]) in (tmp_path / "stack.log").read_text()
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            # Also reap the pre-fix children that escaped the leader's group.
            for pid in pids_file.read_text().split() if pids_file.exists() else []:
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=10)


