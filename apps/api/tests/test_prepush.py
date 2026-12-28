from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
HEAVY = ("make test", "uv run pytest -n auto packages/aiw-scoring", "make tenancy-postgres-test")


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    for name in (
        "docker-compose.yml", "Makefile", "apps/api/scripts/Makefile.prepush", "apps/api/scripts/Makefile.tests",
        "apps/api/scripts/prepush.py", ".github/workflows/api-ci.yml",
    ):
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    for name in ("prepush_process.py", "prepush_ci.py", "plan_ci.py"):
        if (ROOT / "apps/api/scripts" / name).exists():
            shutil.copyfile(ROOT / "apps/api/scripts" / name, repo / "apps/api/scripts" / name)
    (repo / "apps/app/node_modules").mkdir(parents=True)
    (repo / "apps/app/package-lock.json").write_text("{}")
    (repo / "apps/app/node_modules/.package-lock.json").write_text("{}")
    (repo / "apps/api/scripts/psycopg.py").write_text("""
import os
from pathlib import Path
from unittest.mock import MagicMock
class Error(Exception):
    pass
def connect(**kwargs):
    root = Path(os.environ["PROBE_ROOT"])
    assert (kwargs["host"], kwargs["port"]) == ("127.0.0.1", 49161)
    assert kwargs["password"] == (root / "password").read_text()
    marker = (root / "owner").read_text()
    if os.environ.get("PROBE_DOCKER_FAIL") == "remote":
        marker = "unrelated"
    db = MagicMock()
    db.__enter__.return_value.execute.return_value.fetchone.return_value = (marker,)
    return db
""")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    probe = bin_dir / "probe"
    probe.write_text(f"#!{Path(sys.executable).resolve()}\n" + r'''
import fcntl, json, os, pathlib, sys, time
root = pathlib.Path(os.environ["PROBE_ROOT"])
tool = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
if tool == "uv" and args == ["run", "--extra", "dev", "python", "apps/api/scripts/prepush.py"]:
    python = os.environ["PROBE_PYTHON"]
    os.execv(python, [python, "apps/api/scripts/prepush.py"])
if tool == "git":
    base = "a" * 40
    if args == ["status", "--porcelain"]:
        print(os.environ.get("PROBE_STATUS", ""), end="")
    elif args == ["merge-base", "origin/main", "HEAD"]:
        print(base)
    elif args == ["show", "-s", "--format=%h %cs", base]:
        print("aaaaaaa 2026-11-09")
    elif args == ["rev-parse", "HEAD"]:
        print("b" * 40)
    else:
        sources = {
            ("diff", "--name-only", "--no-renames", "-z", base + "..HEAD", "--"): "PROBE_DIFF",
            ("diff", "--name-only", "--no-renames", "-z", "b" * 40 + "..HEAD", "--"): "PROBE_SINCE_PASS",
            ("diff", "--name-only", "--no-renames", "-z", "--cached", "--"): "PROBE_STAGED",
            ("diff", "--name-only", "--no-renames", "-z", "--"): "PROBE_UNSTAGED",
            ("ls-files", "--others", "--exclude-standard", "-z"): "PROBE_UNTRACKED",
        }
        if tuple(args) not in sources:
            sys.exit("unexpected git arguments: " + repr(args))
        value = os.environ.get(sources[tuple(args)], "")
        print(value.replace("\n", "\0"), end="\0" if value else "")
    sys.exit(0)
label = " ".join([tool, *args])
if label in {"make test", "uv run pytest -n auto packages/aiw-scoring", "make tenancy-postgres-test"}:
    with (pathlib.Path.home() / ".cache/aiw/prepush.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            sys.exit("heavy suite ran without the machine lock")
def record(event):
    with (root / "events.jsonl").open("a") as output:
        output.write(json.dumps({"event": event, "command": label, "cwd": os.getcwd(),
            "env": {k: v for k, v in os.environ.items() if k.startswith(("AIW_", "PYTEST_")) or k == "PROBE_STEP_ENV"}}) + "\n")
record("start")
if tool == "docker":
    action = args[0]
    owner = root / "owner"
    failure = os.environ.get("PROBE_DOCKER_FAIL")
    if action == failure:
        sys.exit("daemon unavailable")
    if action == "create":
        owner.write_text(args[args.index("--label") + 1].split("=", 1)[1])
        assert "cluster_name=" + owner.read_text() in args
        (root / "password").write_text(os.environ["POSTGRES_PASSWORD"])
        if failure in {"lost", "foreign", "delayed"}:
            if failure == "foreign":
                owner.write_text("other")
            sys.exit("response lost")
        print("c" * 64)
    elif action == "inspect":
        if failure == "delayed" and not (root / "miss").exists():
            (root / "miss").touch()
            sys.exit("No such container")
        if not owner.exists():
            sys.exit("Error: No such container: " + args[-1])
        print(("c" * 64 + " " if "{{.Id}}" in label else "") + owner.read_text())
    elif action == "rm" and failure == "once" and not (root / "retry").exists():
        (root / "retry").touch()
        sys.exit("busy")
    elif action == "port":
        print("127.0.0.1:49161")
    elif action not in {"start", "exec", "rm"}:
        sys.exit("unexpected docker command")
    if action == os.environ.get("PROBE_STOP"):
        import signal
        (root / "docker.pid").write_text(str(os.getpid()))
        os.kill(os.getppid(), signal.SIGTERM)
        time.sleep(4)
        (root / "docker-finished").touch()
    sys.exit(0)
print("stub output: " + label)
if label == os.environ.get("PROBE_SLEEP"):
    import signal, subprocess
    child = subprocess.Popen([os.environ["PROBE_PYTHON"], "-c", "import time; time.sleep(300)"])
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (root / "sleeping-parent.pid").write_text(str(os.getpid()))
    # Publish readiness only after both PIDs and the signal handler are ready.
    pending = root / "sleeping-child.tmp"
    pending.write_text(str(child.pid))
    pending.replace(root / "sleeping-child.pid")
    while True:
        time.sleep(1)
if label == "make test" and os.environ.get("PROBE_PYTEST") == "1":
    import subprocess
    code = subprocess.call([os.environ["PROBE_PYTHON"], "-m", "pytest", "--noconftest", "-q", str(root / "test_actual.py")])
    if code:
        sys.exit(code)
if label == "make test" and os.environ.get("PROBE_BARRIER") == "1":
    deadline = time.monotonic() + 10
    while not all((root / f"{lane}.started").exists() for lane in ("light", "frontend")):
        if time.monotonic() > deadline:
            sys.exit("light/frontend did not overlap backend")
        time.sleep(0.01)
elif tool == "npm" or (tool == "uv" and args[:3] == ["run", "ruff", "check"]):
    lane = "frontend" if tool == "npm" else "light"
    (root / f"{lane}.started").touch()
    if os.environ.get("PROBE_BARRIER") == "1":
        deadline = time.monotonic() + 10
        while not (root / "backend.finished").exists():
            if time.monotonic() > deadline:
                sys.exit("backend did not overlap light/frontend")
            time.sleep(0.01)
if label == "make test":
    (root / "backend.finished").touch()
record("end")
sys.exit(23 if os.environ.get("PROBE_FAIL") == label else 0)
''')
    probe.chmod(0o755)
    for tool in ("uv", "npm", "make", "git", "docker"):
        (bin_dir / tool).symlink_to(probe)
    (tmp_path / "events.jsonl").touch()
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
        "MAKEFLAGS": "--no-print-directory",
        "PROBE_ROOT": str(tmp_path), "PROBE_PYTHON": sys.executable,
        "PREPUSH_TENANCY": "0",
        "AIW_DATABASE_URL": "postgresql://must-not-reach-light", "AIW_JWT_SIGNING_KEYS": "caller-value",
        "AIW_DATABASE_OWNER_URL": "postgresql://must-not-reach-tenancy",
    }
    # actions/setup-python's shared Linux interpreter needs its loader search path.
    if "LD_LIBRARY_PATH" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
    return repo, env


def invoke(checkout, command=None, **env):
    repo, defaults = checkout
    return subprocess.run(
        command or ["/usr/bin/make", "prepush"], cwd=repo, env={**defaults, **env},
        text=True, capture_output=True, timeout=20,
    )


def events(checkout):
    return [json.loads(line) for line in (Path(checkout[1]["PROBE_ROOT"]) / "events.jsonl").read_text().splitlines()]


def test_parallel_lanes_serialize_heavy_gates_and_preserve_command_contracts(checkout):
    result = invoke(checkout, PREPUSH_TENANCY="1", PROBE_BARRIER="1")
    assert result.returncode == 0, result.stdout + result.stderr
    records = events(checkout)
    starts = [record for record in records if record["event"] == "start"]
    commands = [record["command"] for record in starts]
    assert [command for command in commands if command.startswith("npm ")] == [
        f"npm run {script}" for script in ("lint", "check:api-types", "check:output-rules", "typecheck", "test", "build")
    ]
    assert all(record["cwd"] == str(checkout[0] / "apps/app") for record in starts if record["command"].startswith("npm "))
    assert [(record["event"], record["command"]) for record in records if record["command"] in HEAVY] == [
        (event, command)
        for command in HEAVY
        for event in ("start", "end")
    ]
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    for step in workflow["jobs"]["backend-checks"]["steps"]:
        command = step.get("run", "")
        if command.startswith("uv run") and command != "uv sync --frozen --extra dev":
            assert command in commands, step["name"]
    assert "make import-contracts" in commands
    assert "uv lock --check" in commands
    assert "uv run python apps/api/scripts/check_file_size.py --base origin/main" in commands
    for record in starts:
        if record["command"].startswith(("uv run ruff", "uv run mypy", "uv run python apps/api/scripts/check_", "make import-contracts")):
            assert record["env"]["AIW_DATABASE_URL"] == "sqlite+pysqlite:///:memory:"
            assert record["env"]["AIW_JWT_SIGNING_KEYS"] == '{"v1":"aiw-ci-signing-key-change-me-32b"}'
    run_folder = Path(next(line.removeprefix("Logs: ") for line in result.stdout.splitlines() if line.startswith("Logs: ")))
    assert {path.name for path in run_folder.iterdir()} == {f"{lane}.log" for lane in ("light", "frontend", "backend", "scoring", "tenancy")}
    for path in run_folder.iterdir():
        assert "stub output:" in path.read_text(), path
    last = result.stdout.splitlines()[-1]
    assert all(gate in last for gate in ("release-smoke", "load check", "secret-scan over full history", "actionlint"))


@pytest.mark.parametrize("failure", [
    "uv lock --check",
    "uv run ruff check apps/api/app apps/api/scripts packages/aiw-scoring", "npm run lint", "make test",
    "uv run pytest -n auto packages/aiw-scoring", "make tenancy-postgres-test",
])
def test_failing_lane_fails_command(checkout, failure):
    result = invoke(checkout, PREPUSH_TENANCY="1", PROBE_FAIL=failure)
    assert result.returncode != 0
    assert "FAIL" in result.stdout
    assert any("exit 23" in path.read_text() for path in (checkout[0] / "output/prepush").glob("*/*.log"))
    if failure == "make tenancy-postgres-test":
        assert not (checkout[0] / "output/prepush/tenancy-pass.json").exists()


def test_skipped_tenancy_prints_reason_but_frontend_always_runs(checkout):
    result = invoke(checkout, PROBE_DIFF="docs/guide.md")
    assert result.returncode == 0, result.stdout + result.stderr
    row = next(line for line in result.stdout.splitlines() if line.startswith("tenancy "))
    assert "SKIPPED" in row and "no tenancy inputs changed" in row and "PASS" not in row
    log = next((checkout[0] / "output/prepush").glob("*/tenancy.log"))
    assert "SKIPPED" in log.read_text()
    commands = [record["command"] for record in events(checkout)]
    assert "npm run build" in commands
    assert "make tenancy-postgres-test" not in commands


@pytest.mark.parametrize(("path", "tenancy"), [
    ("apps/api/app/repositories/sql_store.py", True),
    ("apps/api/app/core/operator_api_keys.py", True),
    ("apps/api/scripts/provision_runtime_role.py", True),
    ("packages/another-package/source.py", True),
    ("apps/api/scripts/Makefile.tests", True), ("Makefile", True),
    ("deploy/aws/one-shots/usage-backfill-zero-reported.sql", True),
    ("uv.lock", True), ("pyproject.toml", True),
    ("docs/guide.MARKDOWN", False),
    ("docs/guide.md\napps/app/components/new.tsx", False),
    ("apps/app/components/new.tsx\nuv.lock", True),
    ("docs/guide.md", False), ("apps/app/components/new.tsx", False), ("", True),
])
def test_change_set_selects_tenancy(checkout, path, tenancy):
    result = invoke(checkout, PROBE_DIFF=path)
    assert result.returncode == 0, result.stdout + result.stderr
    commands = [record["command"] for record in events(checkout) if record["event"] == "start"]
    assert "npm run build" in commands
    assert ("make tenancy-postgres-test" in commands) == tenancy
    assert "aaaaaaa 2026-11-09" in result.stdout


def test_force_tenancy_runs_for_docs_only_changes(checkout):
    result = invoke(checkout, PROBE_DIFF="docs/guide.md", PREPUSH_TENANCY="1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(record["command"] == "make tenancy-postgres-test" for record in events(checkout))


def test_ci_environments_override_caller_without_leaking_model_credentials(checkout):
    result = invoke(checkout, PREPUSH_TENANCY="1", AIW_MODEL_PROVIDER="litellm",
                    AIW_LITELLM_BASE_URL="https://must-not-use.invalid", AIW_LITELLM_API_KEY="caller-only",
                    AIW_TEST_ADMIN_URL="postgresql://local-backend-admin",
                    AIW_TENANCY_TEST_ADMIN_URL="postgresql://local-tenancy-admin")
    assert result.returncode == 0, result.stdout + result.stderr
    for record in events(checkout):
        if record["command"] not in HEAVY:
            continue
        env = record["env"]
        for name in ("AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "AIW_LITELLM_BASE_URL", "AIW_LITELLM_API_KEY",
                     "AIW_RUNTIME_ROLE", "AIW_RUNTIME_PASSWORD"):
            assert name not in env, (record["command"], name)
        assert env["AIW_TEST_ADMIN_URL"] == "postgresql://local-backend-admin"
        assert env["AIW_TENANCY_TEST_ADMIN_URL"] == "postgresql://local-tenancy-admin"
        if record["command"] == "make tenancy-postgres-test":
            assert env["AIW_MODEL_PROVIDER"] == "smoke"
            assert env["AIW_BOOTSTRAP_TOKEN"] == "aiw-bootstrap-dev"
            assert env["AIW_JWT_SIGNING_KEYS"] == '{"v1":"aiw-ci-signing-key-change-me-32b"}'
        else:
            assert "AIW_MODEL_PROVIDER" not in env
            assert "AIW_JWT_SIGNING_KEYS" not in env


@pytest.mark.parametrize("source", ["PROBE_STAGED", "PROBE_UNSTAGED", "PROBE_UNTRACKED"])
def test_allowed_dirty_paths_join_committed_change_set(checkout, source):
    result = invoke(checkout, PREPUSH_ALLOW_DIRTY="1", PROBE_STATUS=" M local-file\n",
                    PROBE_DIFF="docs/guide.md", **{source: "apps/api/app/repositories/sql_store.py"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "tree DIRTY: results describe the working tree, not HEAD" in result.stdout
    assert "file-size gate checks HEAD" in result.stdout
    lines = result.stdout.splitlines()
    assert lines[lines.index("lane       result   seconds  reason") - 1].startswith("tree DIRTY:")
    assert any(record["command"] == "make tenancy-postgres-test" for record in events(checkout))
    assert not (checkout[0] / "output/prepush/tenancy-pass.json").exists()


def test_dirty_tree_refuses_every_gate(checkout):
    result = invoke(checkout, PROBE_STATUS=" M modified.py\n?? new.py\n")
    assert result.returncode != 0
    assert "modified.py" in result.stdout and "new.py" in result.stdout
    assert not events(checkout)


def test_missing_or_stale_frontend_dependencies_fail(checkout):
    repo, _ = checkout
    shutil.rmtree(repo / "apps/app/node_modules")
    result = invoke(checkout)
    assert result.returncode != 0 and "node_modules is missing" in result.stdout
    assert "FAIL" in next(line for line in result.stdout.splitlines() if line.startswith("frontend "))
    modules = repo / "apps/app/node_modules"
    modules.mkdir()
    marker = modules / ".package-lock.json"
    marker.write_text("{}")
    os.utime(marker, (1, 1))
    result = invoke(checkout, PROBE_DIFF="apps/app/package-lock.json")
    assert result.returncode != 0 and "run npm ci in apps/app" in result.stdout
    assert "FAIL" in next(line for line in result.stdout.splitlines() if line.startswith("frontend "))


def test_workflow_gate_additions_keep_arguments_and_environment(checkout):
    workflow_path = checkout[0] / ".github/workflows/api-ci.yml"
    workflow = yaml.safe_load(workflow_path.read_text())
    workflow["jobs"]["backend-checks"]["steps"].append({
        "name": "New contract gate", "env": {"PROBE_STEP_ENV": "contract-value"},
        "run": "uv run python apps/api/scripts/check_new_contract.py --strict example.json",
    })
    workflow_path.write_text(yaml.safe_dump(workflow))
    result = invoke(checkout)
    assert result.returncode == 0, result.stdout + result.stderr
    record = next(record for record in events(checkout) if record["command"].endswith("--strict example.json"))
    assert record["env"]["PROBE_STEP_ENV"] == "contract-value"


def test_unmapped_test_environment_fails_before_any_gate(checkout):
    workflow_path = checkout[0] / ".github/workflows/api-ci.yml"
    workflow = yaml.safe_load(workflow_path.read_text())
    workflow["jobs"]["backend-tests"]["env"]["AIW_TEST_TOKEN"] = "${{ secrets.TEST_TOKEN }}"
    workflow_path.write_text(yaml.safe_dump(workflow))
    result = invoke(checkout)
    assert result.returncode != 0
    assert "FAIL" in result.stdout and "AIW_TEST_TOKEN" in result.stdout
    assert not events(checkout)


@pytest.mark.parametrize("step", [
    {"name": "New unmapped gate", "run": "new-gate --strict"},
    {"name": "New unmapped gate", "uses": "example/new-gate@v1"},
])
def test_unmapped_workflow_step_fails_and_names_the_step(checkout, step):
    workflow_path = checkout[0] / ".github/workflows/api-ci.yml"
    workflow = yaml.safe_load(workflow_path.read_text())
    workflow["jobs"]["backend-checks"]["steps"].append(step)
    workflow_path.write_text(yaml.safe_dump(workflow))
    result = invoke(checkout)
    assert result.returncode != 0
    assert "New unmapped gate" in result.stdout + result.stderr


def test_second_lock_holder_waits_then_proceeds(checkout):
    lock_path = Path(checkout[1]["HOME"]) / ".cache/aiw/prepush.lock"
    lock_path.parent.mkdir(parents=True)
    transcript = Path(checkout[1]["PROBE_ROOT"]) / "waiter.log"
    with lock_path.open("w") as holder, transcript.open("w") as output:
        fcntl.flock(holder, fcntl.LOCK_EX)
        process = subprocess.Popen(
            ["/usr/bin/make", "prepush"], cwd=checkout[0], env=checkout[1], stdout=output, stderr=output,
        )
        try:
            deadline = time.monotonic() + 10
            while "Waiting for heavy-lane lock" not in transcript.read_text() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert "Waiting for heavy-lane lock" in transcript.read_text()
            assert process.poll() is None
            assert not any(record["command"] == "make test" for record in events(checkout))
            fcntl.flock(holder, fcntl.LOCK_UN)
            assert process.wait(timeout=15) == 0, transcript.read_text()
            assert any(record["command"] == "make test" for record in events(checkout))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
