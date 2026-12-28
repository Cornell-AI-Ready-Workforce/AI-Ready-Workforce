"""Signals must stop owned child processes and remove the disposable stack."""
import os
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def measured_revision(monkeypatch):
    from scripts import scale_gate
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    listener = MagicMock()
    listener.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 56439)
    monkeypatch.setattr(scale_gate, "socket", SimpleNamespace(socket=lambda: listener))
    monkeypatch.setattr(scale_gate, "git_revision", lambda: "a" * 40)


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_gate_signals_cleanup_during_stack_start(tmp_path, signum):
    docker = tmp_path / "docker"
    # The trap reaps the group-signalled sleep before this shell exits. Without
    # it, the orphaned sleep can stay an unreaped zombie that os.kill still finds.
    # The trap does not kill the child, so the gate must still signal the group.
    docker.write_text('''#!/bin/sh
echo "$*" >> "$SCALE_TEST_CALLS"
case "$*" in
  *" up "*) sleep 60 & child=$!; trap 'wait "$child"; exit 143' TERM
    echo "$child" > "$SCALE_TEST_STARTED"; wait "$child" ;;
esac
''')
    docker.chmod(0o700)
    started, calls = tmp_path / "started", tmp_path / "calls"
    output = tmp_path / "output"
    output.mkdir()
    process = subprocess.Popen([
        sys.executable, "-c", """
import sys
from unittest.mock import MagicMock
sys.path.insert(0, "apps/api")
from scripts import scale_gate
scale_gate.socket = MagicMock()
scale_gate.socket.socket.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 56439)
scale_gate.main()
""", "plans",
        "--family-manifest", str(tmp_path / "manifest.yaml"), "--output", str(tmp_path / "output"),
    ], cwd=Path(__file__).resolve().parents[3], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
       env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "AIW_SCALE_DB_PORT": "0", "SCALE_TEST_STARTED": str(started), "SCALE_TEST_CALLS": str(calls)})
    try:
        deadline = time.monotonic() + 10
        while not started.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(.01)
        assert started.exists(), process.stderr.read() if process.poll() is not None else "startup timed out"
        (output / "runtime-password").write_text("secret")
        child = int(started.read_text())
        process.send_signal(signum)
        # Below the gate's 15-second SIGKILL fallback, so only the group SIGTERM passes.
        assert process.wait(timeout=10) == 128 + signum
        commands = calls.read_text().splitlines()
        assert any("down --volumes --remove-orphans" in command for command in commands)
        projects = {c.split()[2] for c in commands if c.startswith("compose ")}
        assert len(projects) == 1 and projects.pop().startswith("aiw-scale-")
        assert not any(c.startswith("image rm") for c in commands)
        assert not (output / "runtime-password").exists()
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_signal_while_popen_returns_kills_the_new_group(tmp_path, monkeypatch, signum):
    # The subprocess test above hits this window only by chance; here the signal lands inside Popen every time.
    from scripts import scale_gate
    real_popen, children = subprocess.Popen, []

    def popen(args, **kwargs):
        if children:
            return real_popen(["true"], **kwargs)
        children.append(real_popen(["sleep", "60"], **kwargs))
        os.kill(os.getpid(), signum)
        return children[0]

    monkeypatch.setattr(scale_gate.subprocess, "Popen", popen)
    monkeypatch.setattr(scale_gate.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, stdout=""))
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setattr(sys, "argv", ["scale_gate", "plans", "--family-manifest", "unused.yaml",
                                      "--output", str(tmp_path)])
    try:
        with pytest.raises(SystemExit) as exit_info:
            scale_gate.main()
        assert exit_info.value.code == 128 + signum
        with pytest.raises(ProcessLookupError):
            os.killpg(children[0].pid, 0)
    finally:
        if children and children[0].poll() is None:
            os.killpg(children[0].pid, signal.SIGKILL)
            children[0].wait()


@pytest.mark.parametrize("mode", ["plans", "load"])
@pytest.mark.parametrize("result", ["load.json", "plans.json", "participants.json", "seed.json", "runtime-password"])
def test_gate_refuses_prior_output_before_any_work(tmp_path, monkeypatch, capsys, mode, result):
    from scripts import scale_gate

    previous = tmp_path / result
    previous.write_text('{"passed": true}')

    def unexpected(*args, **kwargs):
        pytest.fail("started work before checking the output directory")

    monkeypatch.setattr(scale_gate, "load_identity", unexpected)
    monkeypatch.setattr(scale_gate, "run", unexpected)
    monkeypatch.setattr(scale_gate.subprocess, "run", unexpected)
    monkeypatch.setattr(scale_gate.socket, "socket", unexpected)
    monkeypatch.setattr(sys, "argv", ["scale_gate", mode, "--family-manifest", "unused.yaml",
                                      "--output", str(tmp_path)])
    with pytest.raises(SystemExit) as exit_info:
        scale_gate.main()
    assert exit_info.value.code == 2
    assert str(tmp_path.resolve()) in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [previous]
    assert previous.read_text() == '{"passed": true}'


@pytest.mark.parametrize("fresh", [None, False, True])
def test_plans_mode_requires_a_fresh_passing_report(tmp_path, monkeypatch, fresh):
    from scripts import scale_gate

    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if "apps/api/scripts/seed_scale.py" in command:
            assert command[command.index("--mode") + 1] == "plans"
            (tmp_path / "runtime-password").write_text("secret")
        if "pytest" in command and fresh is not None:
            (tmp_path / "plans.json").write_text(json.dumps({"passed": fresh}))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(scale_gate, "run", run)
    monkeypatch.setattr(scale_gate.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=""))
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setattr(sys, "argv", ["scale_gate", "plans", "--sessions", "2000",
                        "--family-manifest", "unused.yaml", "--output", str(tmp_path)])
    if fresh is True:
        scale_gate.main()
    else:
        with pytest.raises(RuntimeError, match="fresh.*plans.json"):
            scale_gate.main()
    assert not (tmp_path / "runtime-password").exists()
    assert not any("rm" in command for command in commands)


@pytest.mark.parametrize("failure", ["start", "logs", "down"])
def test_gate_cleans_up_and_reports_stage_failures(tmp_path, monkeypatch, failure):
    from scripts import scale_gate
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if ((failure == "start" and "up" in command) or (failure == "down" and "down" in command)):
            raise RuntimeError(failure)
        if "apps/api/scripts/seed_scale.py" in command:
            assert command[command.index("--mode") + 1] == "plans"
            (tmp_path / "runtime-password").write_text("secret")
        if "pytest" in command:
            (tmp_path / "plans.json").write_text('{"passed": true}')
        return subprocess.CompletedProcess(command, 0)

    def subprocess_run(command, **kwargs):
        if failure == "logs" and "logs" in command:
            raise RuntimeError(failure)
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(scale_gate, "run", run)
    monkeypatch.setattr(scale_gate.subprocess, "run", subprocess_run)
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setattr(sys, "argv", ["scale_gate", "plans", "--sessions", "2000",
                        "--family-manifest", "unused.yaml", "--output", str(tmp_path)])
    with pytest.raises(RuntimeError, match=failure):
        scale_gate.main()
    assert any("down" in command for command in commands)
    assert not any("rm" in command for command in commands)
    assert not (tmp_path / "runtime-password").exists()
    assert "AIW_SCALE_RUNTIME_PASSWORD" not in os.environ


@pytest.mark.parametrize("outcome", [
    "partial logs", "missing sample", "stats error", "occupied driver",
    "success", "failure", "interrupted", "cleanup failure", "no host network", "image removal failure",
])
def test_load_gate_runs_and_removes_container_driver(tmp_path, monkeypatch, outcome):
    from scripts import scale_gate

    from scripts import scale_local
    monkeypatch.setattr(scale_local, "uuid4", lambda: SimpleNamespace(hex="a" * 32))
    project = "aiw-scale-" + "a" * 32
    cid = "b" * 64
    driver = f"{project}-driver"
    output = tmp_path / "output"
    commands = []
    inventory = [
        {"Name": f"{service}-{i}", "Service": service, "ID": f"{service}-{i}",
         "Publishers": [{"TargetPort": port, "PublishedPort": port + i}]}
        for service, port in (("api", 8000), ("app", 3000)) for i in (1, 2)
    ]
    sampled = threading.Event()
    binding = []

    def run(command, **kwargs):
        commands.append(command)
        stdout = None
        if command[-3:] == ["config", "--images", "postgres"]:
            stdout = "postgres:test-image\n"
        elif "pg_isready" in command:
            assert command[:10] == ["docker", "run", "--rm", "--network", "host", "postgres:test-image",
                                    "pg_isready", "-h", "127.0.0.1", "-p"]
            assert command[10] == "56439"
            if outcome == "no host network":
                raise subprocess.CalledProcessError(2, command)
        elif command[:3] == ["docker", "image", "rm"] and outcome == "image removal failure":
            raise subprocess.CalledProcessError(1, command)
        elif "apps/api/scripts/seed_scale.py" in command:
            (output / "runtime-password").write_text("secret")
            (output / "participants.json").write_text("[]")
        elif "--build" in command:
            assert "app=2" in command and "app" in command
            binding.append(kwargs["env"]["AIW_SCALE_BINDING_SECRET"])
        elif command[-3:] == ["ps", "--format", "json"]:
            stdout = json.dumps(inventory)
        elif "apps/api/scripts/workspace_load.py" in command:
            if outcome == "occupied driver":
                raise subprocess.CalledProcessError(125, command)
            Path(command[command.index("--cidfile") + 1]).write_text(cid)
            assert sampled.wait(timeout=2)
            assert binding == [kwargs["env"]["AIW_SESSION_BINDING_SECRET"]]
            if outcome == "interrupted":
                os.kill(os.getpid(), signal.SIGTERM)
            if outcome == "failure":
                raise subprocess.CalledProcessError(1, command)
            (output / "load.json").write_text(json.dumps({
                "failures": [], "p95_budgets_ms": {}, "request_routes": {},
                "driver_started_at": 10, "driver_finished_at": 20,
            }))
        return subprocess.CompletedProcess(command, 0, stdout=stdout)

    def subprocess_run(command, **kwargs):
        commands.append(command)
        if "inspect" in command:
            return subprocess.CompletedProcess(command, 0, stdout=os.environ["AIW_SCALE_OWNER"])
        if "stats" in command:
            sampled.set()
            if outcome == "stats error":
                raise subprocess.TimeoutExpired(command, 15)
            samples = [json.dumps({"Name": row["Name"], "CPUPerc": "10%"}) for row in inventory]
            return subprocess.CompletedProcess(command, 0, stdout="\n".join(samples[1:] if outcome == "missing sample" else samples))
        if "logs" in command:
            for service in ("api", "worker"):
                event = {"event": "scale_pool_acquire", "service": service, "wait_ms": 2, "timestamp": 15}
                kwargs["stdout"].write(f"{service}-1 | {json.dumps(event)}\n")
            if outcome == "partial logs":
                return subprocess.CompletedProcess(command, 1)
        if command == ["docker", "rm", "-f", "-v", cid]:
            if outcome == "success":
                return subprocess.CompletedProcess(command, 1, stderr=f"Error response from daemon: No such container: {cid}\n")
            if outcome == "cleanup failure":
                return subprocess.CompletedProcess(command, 1, stderr="Cannot connect to the Docker daemon")
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scale_gate, "run", run)
    monkeypatch.setattr(scale_gate.subprocess, "run", subprocess_run)
    monkeypatch.setattr(scale_gate, "load_identity", lambda: {"revision": "a" * 40, "dirty": False})
    monkeypatch.setattr(scale_gate, "add_worker_report", lambda *args, **kwargs: None)
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setattr(sys, "argv", ["scale_gate", "load", "--family-manifest", "unused.yaml",
                                    "--api-containers", "2", "--app-containers", "2", "--output", "output"])
    if outcome == "occupied driver":
        with pytest.raises(subprocess.CalledProcessError):
            scale_gate.main()
        assert not any(c[:2] == ["docker", "rm"] for c in commands)
        return
    if outcome in {"partial logs", "missing sample", "stats error"}:
        with pytest.raises(RuntimeError):
            scale_gate.main()
        report = json.loads((output / "load.json").read_text())
        assert report["passed"] is False
        code = {"partial logs": "incomplete_container_logs", "missing sample": "missing_container_samples",
                "stats error": "resource_sampling_failed"}[outcome]
        assert code in report["failures"]
        assert any("down" in command for command in commands)
        return
    if outcome == "interrupted":
        with pytest.raises(SystemExit) as exit_info:
            scale_gate.main()
        assert exit_info.value.code == 128 + signal.SIGTERM
    elif outcome == "failure":
        with pytest.raises(subprocess.CalledProcessError):
            scale_gate.main()
    elif outcome == "cleanup failure":
        with pytest.raises(RuntimeError, match="Cannot connect to the Docker daemon"):
            scale_gate.main()
    elif outcome == "no host network":
        with pytest.raises(RuntimeError, match="host networking") as error:
            scale_gate.main()
        assert "Colima" in str(error.value) and "Docker Desktop for Mac" in str(error.value)
        assert any("down" in command for command in commands)
        assert not any("apps/api/scripts/seed_scale.py" in command or "--build" in command for command in commands)
        return
    elif outcome == "image removal failure":
        with pytest.raises(subprocess.CalledProcessError) as error:
            scale_gate.main()
        assert error.value.cmd == ["docker", "image", "rm", f"{project}-api"]
    else:
        scale_gate.main()

    [probe] = [command for command in commands if "pg_isready" in command]
    [seed] = [command for command in commands if "apps/api/scripts/seed_scale.py" in command]
    assert next(c for c in commands if "up" in c)[-4:] == ["up", "-d", "--wait", "postgres"]
    assert 0 < commands.index(probe) < commands.index(seed)
    assert seed[seed.index("--mode") + 1] == "load"
    assert "worker=3" in next(command for command in commands if "--build" in command)
    [launch] = [command for command in commands if "apps/api/scripts/workspace_load.py" in command]
    output = output.resolve()
    assert launch == [
        "docker", "run", "--rm", "--init", "--name", driver, "--cidfile", str(output / "driver.cid"), "--network", "host",
        "--env", "AIW_SESSION_BINDING_SECRET",
        "--ulimit", "nofile=65536:65536", "--user", f"{os.getuid()}:{os.getgid()}",
        "-v", f"{output}:{output}", f"{project}-api",
        "python", "apps/api/scripts/workspace_load.py", "--mode", "batch", "--base-url", "http://127.0.0.1:8001",
        "--manifest", str(output / "participants.json"), "--participants", "200", "--seed", "406",
        "--allow-pending", "--active-seconds", "300", "--output", str(output / "load.json"),
        "--api-base-url", "http://127.0.0.1:8002",
        "--app-base-url", "http://127.0.0.1:3001", "--app-base-url", "http://127.0.0.1:3002",
    ]
    cleanup = ["docker", "rm", "-f", "-v", cid]
    assert commands.index(launch) < commands.index(cleanup)
    [down] = [command for command in commands if command[-3:] == ["down", "--volumes", "--remove-orphans"]]
    assert commands.index(cleanup) < commands.index(down)
    assert commands.index(down) < commands.index(["docker", "image", "rm", f"{project}-api"])
    assert commands.index(down) < commands.index(["docker", "image", "rm", f"{project}-app"])
    assert not (output / "runtime-password").exists()


@pytest.mark.parametrize("workers", [1, 2])
def test_load_requires_three_workers_for_200_people(tmp_path, monkeypatch, capsys, workers):
    from scripts import scale_gate

    def unexpected(*args, **kwargs):
        pytest.fail("started work before checking worker capacity")

    monkeypatch.setattr(scale_gate, "run", unexpected)
    monkeypatch.setattr(scale_gate, "load_identity", unexpected)
    monkeypatch.setattr(sys, "argv", ["scale_gate", "load", "--participants", "200",
                        "--worker-containers", str(workers), "--family-manifest", "unused.yaml",
                        "--output", str(tmp_path)])
    with pytest.raises(SystemExit) as error:
        scale_gate.main()
    assert error.value.code == 2
    assert "--worker-containers" in capsys.readouterr().err


@pytest.mark.parametrize("block", ["context", "host", "occupied", "locked"])
def test_gate_refuses_unsafe_start(tmp_path, monkeypatch, block):
    import fcntl
    from scripts import scale_gate
    monkeypatch.setattr(sys, "argv", ["scale_gate", "plans", "--family-manifest", "unused",
                                     "--output", str(tmp_path)])
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "ssh://remote.example.test" if block == "host" else "")
    commands = []

    def inspect(command, **kwargs):
        commands.append(command)
        if "context" in command:
            endpoint = "ssh://remote.example.test" if block == "context" else "unix:///var/run/docker.sock"
            return subprocess.CompletedProcess(command, 0, stdout=endpoint)
        return subprocess.CompletedProcess(command, 0, stdout="occupied" if block == "occupied" else "")

    monkeypatch.setattr(scale_gate.subprocess, "run", inspect)
    monkeypatch.setattr(scale_gate, "run", lambda *a, **k: pytest.fail("started stack"))
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        if block == "locked":
            fcntl.flock(fd, fcntl.LOCK_EX)
        with pytest.raises((RuntimeError, ValueError, SystemExit)):
            scale_gate.main()
        if block == "locked":
            assert not commands
    finally:
        os.close(fd)
