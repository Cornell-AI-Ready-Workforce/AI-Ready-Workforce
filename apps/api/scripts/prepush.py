"""Run local pre-push gates, with one machine-wide lock for database-heavy suites."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
from fnmatch import fnmatch
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
from typing import Iterator
from uuid import uuid4

import psycopg
import yaml

from prepush_ci import CI_ONLY, LOCAL_DATABASE_ENV, RECIPE_ENV
from prepush_process import Result, Step, Stop, finish_group, handle_signals, run_lane
from plan_ci import tenancy_required


DOCS_CONDITION = "${{ hashFiles('docs/tests/*.py') != '' }}"


def light_steps(root: Path) -> list[Step]:
    """Read CI's gate commands and environments; reject unmapped steps by name."""
    workflow = yaml.safe_load((root / ".github/workflows/api-ci.yml").read_text())
    job = workflow["jobs"]["backend-checks"]
    steps = [Step("uv lock --check", root)]
    for step in job["steps"]:
        if "run" not in step:
            if step.get("uses", "").split("@")[0] not in {"actions/checkout", "actions/setup-python", "astral-sh/setup-uv"}:
                raise ValueError(f"Unmapped backend-checks step: {step.get('name', step)}")
            continue
        name, command = step.get("name", step["run"]), step["run"]
        if command in CI_ONLY["runner setup and private-file removal"]:
            continue
        words = shlex.split(command)
        supported = (
            words[:3] in (["uv", "run", "ruff"], ["uv", "run", "mypy"])
            or words == ["make", "import-contracts"]
            or (words[:3] == ["uv", "run", "python"] and len(words) >= 4
                and fnmatch(words[3], "apps/api/scripts/check_*.py"))
        )
        if name == "Check internal documentation when included" and command == "make test-docs" and step.get("if") == DOCS_CONDITION:
            if not any((root / "docs/tests").glob("*.py")):
                continue
            supported = True
        elif "if" in step:
            supported = False
        env = {**workflow.get("env", {}), **job.get("env", {}), **step.get("env", {})}
        if not supported or any("${{" in str(value) for value in env.values()):
            raise ValueError(f"Unmapped backend-checks step: {name} ({command})")
        directory = step.get("working-directory", job.get("defaults", {}).get("run", {}).get("working-directory", "."))
        steps.append(Step(command, root / directory, {key: str(value) for key, value in env.items()}))
    for gate in ("check_file_size", "check_repo_rules"):
        steps.append(Step(f"uv run python apps/api/scripts/{gate}.py --base origin/main", root,
                          {**workflow.get("env", {}), **job.get("env", {})}))
    return steps


def changed_paths(root: Path, base: str, allow_dirty: bool) -> list[str]:
    sources = [["diff", "--name-only", "--no-renames", "-z", f"{base}..HEAD", "--"]]
    if allow_dirty:
        sources.extend([
            ["diff", "--name-only", "--no-renames", "-z", "--cached", "--"],
            ["diff", "--name-only", "--no-renames", "-z", "--"],
            ["ls-files", "--others", "--exclude-standard", "-z"],
        ])
    groups = [subprocess.check_output(["git", *args], cwd=root).decode(
        "utf-8", errors="surrogateescape").split("\0")[:-1] for args in sources]
    return [path for paths in groups for path in paths]


def tenancy_skip_reason(root: Path, paths: list[str], allow_dirty: bool) -> str:
    if os.environ.get("PREPUSH_TENANCY") == "1":
        return ""
    if not tenancy_required(paths, root):
        return "no tenancy inputs changed against origin/main merge-base"
    evidence = root / "output/prepush/tenancy-pass.json"
    if not evidence.exists():
        return ""
    try:
        revision = json.loads(evidence.read_text())["revision"]
        if not isinstance(revision, str) or re.fullmatch(r"[0-9a-f]{40}", revision) is None:
            raise ValueError("invalid evidence revision")
        since_pass = changed_paths(root, revision, allow_dirty)
        if not since_pass or not tenancy_required(since_pass, root):
            return f"reuse passing tenancy evidence from {revision}; inputs unchanged"
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"Tenancy evidence unavailable ({type(exc).__name__}); full suite required", flush=True)
    return ""


def record_tenancy_pass(root: Path, revision: str) -> None:
    if (subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip() != revision
            or subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True)):
        print("Tenancy evidence not saved: checkout changed during checks", flush=True)
        return
    evidence = root / "output/prepush/tenancy-pass.json"
    pending = evidence.with_suffix(".tmp")
    pending.write_text(json.dumps({"revision": revision}) + "\n")
    pending.replace(evidence)


def lane_steps(root: Path) -> dict[str, list[Step]]:
    workflow = yaml.safe_load((root / ".github/workflows/api-ci.yml").read_text())

    def test_env(lane: str, job_name: str, step_name: str) -> dict[str, str]:
        job = workflow["jobs"][job_name]
        step = next((step for step in job["steps"] if step.get("name") == step_name), None)
        if step is None:
            raise ValueError(f"Missing api-ci step: {job_name}: {step_name}")
        env = {**workflow.get("env", {}), **job.get("env", {}), **step.get("env", {})}
        values = {name: str(value) for name, value in env.items()
                  if name not in LOCAL_DATABASE_ENV and name not in RECIPE_ENV[lane]}
        for name, value in values.items():
            if "${{" in value:
                raise ValueError(f"Unmapped api-ci environment: {job_name}: {name}")
        return values

    return {
        "frontend": [Step(f"npm run {script}", root / "apps/app", workflow.get("env", {}))
                     for script in ("lint", "check:api-types", "check:output-rules", "typecheck", "test", "build")],
        "backend": [Step("make test", root, test_env("backend", "backend-tests", "Run tests"))],
        "scoring": [Step("uv run pytest -n auto packages/aiw-scoring", root,
                         test_env("scoring", "scoring-tests", "Run tests"))],
        "tenancy": [Step("env -u AIW_DATABASE_URL -u AIW_DATABASE_OWNER_URL make tenancy-postgres-test", root,
                         test_env("tenancy", "release-checks", "RLS / tenant-isolation suite (Postgres)"))],
    }


def frontend_failure(root: Path, paths: list[str]) -> str:
    modules = root / "apps/app/node_modules"
    if not modules.is_dir():
        return "apps/app/node_modules is missing; run npm ci in apps/app"
    if "apps/app/package-lock.json" in paths:
        lock = root / "apps/app/package-lock.json"
        installed = modules / ".package-lock.json"
        if not lock.is_file() or not installed.is_file() or installed.stat().st_mtime_ns < lock.stat().st_mtime_ns:
            return "frontend dependencies are stale; run npm ci in apps/app"
    return ""


@contextmanager
def heavy_lock(stop: Stop) -> Iterator[bool]:
    path = Path.home() / ".cache/aiw/prepush.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        waiting = False
        while not stop.requested:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not waiting:
                    print(f"Waiting for heavy-lane lock: {path}", flush=True)
                    waiting = True
                time.sleep(0.05)
        else:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def docker(*args: str, stop: Stop | None = None, password: str = "", deadline: float | None = None) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("AIW_", "PYTEST_"))}
    if password:
        env["POSTGRES_PASSWORD"] = password
    if stop and stop.requested:
        raise RuntimeError(stop.reason)
    if deadline is None:
        deadline = time.monotonic() + (60 if stop else 30)
    with subprocess.Popen(["docker", *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as process:
        try:
            while True:
                if stop and stop.requested:
                    raise RuntimeError(stop.reason)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError(f"docker {args[0]} timed out")
                try:
                    stdout, stderr = process.communicate(timeout=min(0.05, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.returncode is None:
                finish_group(process)
        if process.returncode:
            raise RuntimeError(f"docker {args[0]}: {stderr.strip() or process.returncode}")
        return stdout.strip()


def cleanup_container(name: str, container: str, owner: str, results: list[Result]) -> None:
    started = time.monotonic()
    deadline = started + 2
    failures = 0
    while True:
        try:
            identity = docker("inspect", "--type", "container", "--format",
                              '{{.Id}} {{index .Config.Labels "aiw.prepush.owner"}}', container or name,
                              deadline=None if container else deadline)
            actual, _, label = identity.partition(" ")
            if label != owner or not re.fullmatch("[0-9a-f]{64}", actual) or (container and actual != container):
                raise RuntimeError("container ID or ownership label mismatch")
            container = actual
            docker("rm", "-f", container)
            return
        except (OSError, RuntimeError) as exc:
            if "no such container" in str(exc).lower() or "no such object" in str(exc).lower():
                # The daemon may still be creating the container after the CLI exited.
                if not container and time.monotonic() + 0.2 < deadline:
                    time.sleep(0.1)
                    continue
                return
            failures += 1
            if failures == 2 or (not container and time.monotonic() >= deadline):
                results.append(Result("cleanup", "FAIL", time.monotonic() - started, f"{name}: {exc}"))
                return


@contextmanager
def database(root: Path, lanes: dict[str, list[Step]], stop: Stop, results: list[Result]) -> Iterator[str]:
    backend = os.environ.get("AIW_TEST_ADMIN_URL", "")
    tenancy = os.environ.get("AIW_TENANCY_TEST_ADMIN_URL", "")
    name = container = ""
    try:
        try:
            if not (backend or tenancy or stop.requested):
                compose = yaml.safe_load((root / "docker-compose.yml").read_text())
                image = compose["services"]["postgres"]["image"]
                name = f"aiw-prepush-{uuid4().hex}"
                owner = uuid4().hex
                password = uuid4().hex
                container = docker(
                    "create", "--name", name, "--label", f"aiw.prepush.owner={owner}",
                    "--publish", "127.0.0.1::5432", "--tmpfs", "/var/lib/postgresql",
                    "-e", "POSTGRES_USER=aiw", "-e", "POSTGRES_PASSWORD",
                    "-e", "POSTGRES_DB=aiw_demo", image, "-c", "max_connections=400",
                    "-c", f"cluster_name={owner}", stop=stop, password=password,
                )
                if not re.fullmatch("[0-9a-f]{64}", container):
                    container = ""
                    raise RuntimeError("docker create returned no valid container ID")
                docker("start", container, stop=stop)
                address = docker("port", container, "5432/tcp", stop=stop)
                if not re.fullmatch(r"127\.0\.0\.1:\d+", address):
                    raise ValueError(f"unexpected PostgreSQL binding: {address}")
                # The entrypoint's temporary initialization server accepts only Unix sockets.
                docker("exec", container, "sh", "-ec",
                       "until pg_isready -h 127.0.0.1 -U aiw -d aiw_demo; do sleep 0.2; done", stop=stop)
                # A remote daemon publishes on its own loopback interface.
                try:
                    with psycopg.connect(host="127.0.0.1", port=int(address.split(":")[1]), user="aiw",
                                         password=password, dbname="aiw_demo", connect_timeout=3,
                                         options="-c statement_timeout=3000") as conn:
                        if conn.execute("SHOW cluster_name").fetchone() != (owner,):
                            raise RuntimeError("loopback PostgreSQL is not the private container")
                except psycopg.Error:
                    raise RuntimeError("Cannot verify loopback PostgreSQL. Check the Docker context.") from None
                backend = f"postgresql+psycopg://aiw:{password}@{address}/aiw_demo"
            for lane in ("backend", "scoring", "tenancy"):
                for step in lanes[lane]:
                    step.env.update(AIW_TEST_ADMIN_URL=backend or tenancy,
                                    AIW_TENANCY_TEST_ADMIN_URL=tenancy or backend)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, yaml.YAMLError, subprocess.TimeoutExpired) as exc:
            yield f"Private PostgreSQL startup failed: {exc}"
        else:
            yield ""
    finally:
        if name:
            cleanup_container(name, container, owner, results)


def print_results(results: list[Result], dirty: bool = False) -> None:
    if dirty:
        print("tree DIRTY: results describe the working tree, not HEAD; file-size gate checks HEAD.")
    print("lane       result   seconds  reason")
    for result in results:
        print(f"{result.lane:<10} {result.status:<7} {result.seconds:8.2f}  {result.reason}")
    print("Only CI: " + ", ".join(CI_ONLY) + ".", flush=True)


def execute_lane(lane: str, steps: list[Step], folder: Path, stop: Stop, skip: str = "", failure: str = "") -> Result:
    started = time.monotonic()
    try:
        return run_lane(lane, steps, folder, stop, skip, failure)
    except Exception as exc:
        reason = f"unexpected {type(exc).__name__} in {lane}: {exc}"
        if not stop.failure:
            stop.failure = reason
        try:
            with (folder / f"{lane}.log").open("a") as log:
                log.write(f"FAIL: {reason}\n")
        except OSError:
            pass  # The final table still reports the failure when the lane log cannot be written.
        return Result(lane, "FAIL", time.monotonic() - started, reason)


def run(stop: Stop) -> int:
    root = Path(__file__).resolve().parents[3]
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True)
    allow_dirty = os.environ.get("PREPUSH_ALLOW_DIRTY") == "1"
    if status and not allow_dirty:
        print(f"Uncommitted files:\n{status}Refusing prepush; commit changes or set PREPUSH_ALLOW_DIRTY=1.", flush=True)
        return 1
    output = root / "output/prepush"
    output.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=output))
    print(f"Logs: {folder}", flush=True)
    try:
        base = subprocess.check_output(["git", "merge-base", "origin/main", "HEAD"], cwd=root, text=True).strip()
        description = subprocess.check_output(["git", "show", "-s", "--format=%h %cs", base], cwd=root, text=True).strip()
        print(f"Base: {description} (merge-base of origin/main and HEAD)", flush=True)
        paths, light = changed_paths(root, base, allow_dirty), light_steps(root)
        lanes = lane_steps(root)
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        (folder / "light.log").write_text(f"FAIL: {exc}\n")
        results = [Result("light", "FAIL", reason=str(exc))]
        for lane in ("frontend", "backend", "scoring", "tenancy"):
            results.append(run_lane(lane, [], folder, stop, "prepush planning failed"))
        print_results(results, bool(status))
        return 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        light_future = pool.submit(execute_lane, "light", light, folder, stop)
        frontend_future = pool.submit(execute_lane, "frontend", lanes["frontend"], folder, stop,
                                      failure=frontend_failure(root, paths))
        results = []
        with heavy_lock(stop), database(root, lanes, stop, results) as failure:
            backend = execute_lane("backend", lanes["backend"], folder, stop, failure=failure)
            scoring = execute_lane("scoring", lanes["scoring"], folder, stop, failure=failure)
            tenancy_skip = tenancy_skip_reason(root, paths, allow_dirty)
            if not tenancy_skip:
                (root / "output/prepush/tenancy-pass.json").unlink(missing_ok=True)
            tenancy = execute_lane("tenancy", lanes["tenancy"], folder, stop, tenancy_skip, failure)
            if tenancy.status == "PASS" and not status:
                record_tenancy_pass(root, revision)
            results.extend([light_future.result(), frontend_future.result(), backend, scoring, tenancy])
    print_results(results, bool(status))
    return (128 + stop.number) if stop.number else int(any(result.status == "FAIL" for result in results))


def main() -> int:
    if sys.platform == "darwin":
        # A Mac that idles into sleep suspends the suites and fails their time limits. This exits with this process.
        subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
    with handle_signals() as stop:
        return run(stop)


if __name__ == "__main__":
    raise SystemExit(main())
