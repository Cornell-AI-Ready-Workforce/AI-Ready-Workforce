import json
from pathlib import Path
import shlex
import sys

import pytest

from app.core import startup_probe
from app.db.session import engine
from app.workers import main as worker


@pytest.mark.parametrize(("deployed", "unsafe"), [(True, False), (True, True), (False, False)])
def test_worker_start_path_checks_runtime_role_before_work(monkeypatch, deployed, unsafe):
    args = []
    if deployed:
        path = Path("deploy/aws/ecs/task-definitions/worker.json")
        task = json.loads(path.read_text())
        command = next(
            container["command"] for container in task["containerDefinitions"] if container["name"] == "worker"
        )
        _, launch = command[-1].split(" && ", maxsplit=1)
        launch_args = shlex.split(launch)
        assert launch_args[:4] == ["exec", "python", "-m", "app.workers.main"]
        args = launch_args[4:]
    monkeypatch.setattr(sys, "argv", ["app.workers.main", *args])
    calls = []
    message = "runtime role 'fixture' has rolbypassrls=true — must not bypass RLS"

    def probe(database_engine):
        assert database_engine is engine
        calls.append("probe")
        if unsafe:
            raise startup_probe.StartupProbeError(message)

    def run_worker(*, once):
        assert not once
        calls.append("worker")
        return 0

    monkeypatch.setattr(worker, "configure_worker_logging", lambda: calls.append("configure_logging"))
    monkeypatch.setattr(engine, "dispose", lambda: calls.append("dispose"))
    monkeypatch.setattr(startup_probe, "run_startup_probe", probe)
    monkeypatch.setattr(worker, "run_worker", run_worker)
    if unsafe:
        def log_error(line):
            assert json.loads(line) == {"event": "startup_probe_failed", "error": message}
            calls.append("log_error")

        monkeypatch.setattr(worker.logger, "error", log_error)
        with pytest.raises(SystemExit) as error:
            worker.main()
        assert error.value.code == message
        assert calls == ["configure_logging", "probe", "log_error"]
    else:
        assert worker.main() == 0
        assert calls == (["configure_logging", "probe", "dispose", "worker"] if deployed
                         else ["configure_logging", "worker"])
