from __future__ import annotations

import argparse
import shlex
import subprocess
import tempfile
from pathlib import Path

from app.services.session_executor import DockerSessionExecutor, ExecutionActor, PythonExecutionRequest
from app.services.session_runtime_profiles import RuntimeProfile, load_runtime_profile


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)


def _assert_ok(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def _docker_base_command(profile: RuntimeProfile, image: str) -> list[str]:
    return [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--cpus",
        profile.resource_limits.cpus,
        "--memory",
        profile.resource_limits.memory,
        "--pids-limit",
        str(profile.resource_limits.pids),
        "--read-only",
        "--tmpfs",
        profile.resource_limits.tmpfs,
        "--security-opt",
        "no-new-privileges",
        "--cap-drop",
        "ALL",
        "--user",
        "65534:65534",
        image,
    ]


def _check_executor(image: str) -> None:
    executor = DockerSessionExecutor(image=image)
    result = executor.run_python(
        PythonExecutionRequest(
            session_id="runtime-smoke",
            actor=ExecutionActor(actor_type="candidate", actor_id="candidate-smoke"),
            segments=["print('session runtime ok')"],
        )
    )
    _assert_ok(result["ok"] is True, f"executor returned failed result: {result}")
    _assert_ok(result["stdout"] == "session runtime ok\n", f"unexpected executor stdout: {result}")
    _assert_ok(result["runtime_backend"] == "docker", f"unexpected backend: {result}")


def _check_hydration(image: str) -> None:
    with tempfile.TemporaryDirectory() as raw_dir:
        dataset = Path(raw_dir) / "probe.csv"
        dataset.write_text("value\n2\n3\n", encoding="utf-8")
        executor = DockerSessionExecutor(image=image)
        result = executor.run_python(
            PythonExecutionRequest(
                session_id="runtime-smoke",
                actor=ExecutionActor(actor_type="candidate", actor_id="candidate-smoke"),
                segments=[
                    "import pandas as pd\n"
                    "df = pd.read_csv(DATASETS['probe'])\n"
                    "print(int(df['value'].sum()))"
                ],
                dataset_paths={"probe": str(dataset)},
                memory_limit_bytes=1024 * 1024 * 1024,
            )
        )
    _assert_ok(result["ok"] is True, f"hydration run failed: {result}")
    _assert_ok(result["stdout"] == "5\n", f"hydration stdout mismatch: {result}")


def _check_egress_denied(profile: RuntimeProfile, image: str) -> None:
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "except OSError:\n"
        "    print('egress denied')\n"
        "else:\n"
        "    raise SystemExit('egress unexpectedly allowed')\n"
    )
    completed = _run([*_docker_base_command(profile, image), "python", "-c", code])
    _assert_ok(completed.returncode == 0, completed.stderr or completed.stdout)
    _assert_ok("egress denied" in completed.stdout, f"egress probe did not deny: {completed.stdout}")


def _check_disposable_state(profile: RuntimeProfile, image: str) -> None:
    write_code = "from pathlib import Path\nPath('/tmp/aiw_state_probe').write_text('state')\nprint('wrote')"
    read_code = (
        "from pathlib import Path\n"
        "if Path('/tmp/aiw_state_probe').exists():\n"
        "    raise SystemExit('container state persisted')\n"
        "print('state disposable')\n"
    )
    wrote = _run([*_docker_base_command(profile, image), "python", "-c", write_code])
    _assert_ok(wrote.returncode == 0, wrote.stderr or wrote.stdout)
    checked = _run([*_docker_base_command(profile, image), "python", "-c", read_code])
    _assert_ok(checked.returncode == 0, checked.stderr or checked.stdout)
    _assert_ok("state disposable" in checked.stdout, f"state probe failed: {checked.stdout}")


def _check_profile_cli_tools(profile: RuntimeProfile, image: str) -> None:
    for tool in profile.cli_tools:
        completed = _run([*_docker_base_command(profile, image), "sh", "-lc", f"command -v {shlex.quote(tool)}"])
        _assert_ok(completed.returncode == 0, f"runtime profile tool missing: {tool}")


def _check_profile_imports(profile: RuntimeProfile, image: str) -> None:
    imports = "\n".join(f"import {module}" for module in profile.smoke_imports)
    code = f"{imports}\nprint('runtime profile imports ok')\n"
    completed = _run([*_docker_base_command(profile, image), "python", "-c", code])
    _assert_ok(completed.returncode == 0, completed.stderr or completed.stdout)
    _assert_ok("runtime profile imports ok" in completed.stdout, completed.stdout)


# duckdb 2 no longer opens a database on import, so the import probe does not
# start the engine. Run a query over a pandas frame, as candidate code does.
_DUCKDB_PANDAS_PROBE = (
    "import duckdb, pandas\n"
    "frame = pandas.DataFrame({'team': ['a', 'b', 'a'], 'hours': [1, 2, 3]})\n"
    "rows = duckdb.sql('select team, sum(hours) from frame group by team order by team').fetchall()\n"
    "assert rows == [('a', 4), ('b', 2)], rows\n"
    "print('duckdb engine ok')\n"
)


def _check_duckdb_engine(profile: RuntimeProfile, image: str) -> None:
    if not {"duckdb", "pandas"} <= set(profile.smoke_imports):
        return
    completed = _run([*_docker_base_command(profile, image), "python", "-c", _DUCKDB_PANDAS_PROBE])
    _assert_ok(completed.returncode == 0, completed.stderr or completed.stdout)
    _assert_ok("duckdb engine ok" in completed.stdout, completed.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test the local Docker session runtime image.")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--image", default=None)
    args = parser.parse_args()
    profile = load_runtime_profile(args.profile)
    image = args.image or profile.image

    inspect = _run(["docker", "image", "inspect", image])
    _assert_ok(inspect.returncode == 0, f"Docker image not found: {image}")

    _check_executor(image)
    _check_hydration(image)
    _check_profile_cli_tools(profile, image)
    _check_profile_imports(profile, image)
    _check_duckdb_engine(profile, image)
    _check_egress_denied(profile, image)
    _check_disposable_state(profile, image)
    print(f"session-runtime-smoke: ok profile={profile.profile_id}")


if __name__ == "__main__":
    main()
