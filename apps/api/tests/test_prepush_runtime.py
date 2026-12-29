from __future__ import annotations

import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

from test_prepush import ROOT, checkout as checkout, events, invoke


def test_heavy_targets_use_existing_recipes(checkout):
    repo, env = checkout
    for target in ("test", "tenancy-postgres-test"):
        expected = subprocess.check_output(
            ["/usr/bin/make", "-f", "apps/api/scripts/Makefile.tests", "-n", target], cwd=repo, env=env,
        )
        actual = subprocess.check_output(["/usr/bin/make", "-n", target], cwd=repo, env=env)
        assert actual.endswith(expected)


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
            assert removals(checkout) == ["c" * 64]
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


HEAVY = {"make test", "uv run pytest -n auto packages/aiw-scoring", "make tenancy-postgres-test"}


def test_private_postgres_per_run(checkout):
    image = "postgres:fixture@sha256:" + "a" * 64
    (checkout[0] / "docker-compose.yml").write_text(f"services:\n  postgres:\n    image: {image}\n")
    for failure in ("", "make test"):
        result = invoke(checkout, PREPUSH_TENANCY="1", PROBE_FAIL=failure)
        assert bool(result.returncode) == bool(failure), result.stdout
    starts = [row for row in events(checkout) if row["event"] == "start"]
    creates = [row["command"].split() for row in starts if row["command"].startswith("docker create ")]
    assert len(creates) == 2
    assert len({args[args.index("--name") + 1] for args in creates}) == 2
    assert len({args[args.index("--label") + 1] for args in creates}) == 2
    for args in creates:
        assert image in args and "max_connections=400" in args
        assert "127.0.0.1::5432" in args and args[args.index("--tmpfs") + 1] == "/var/lib/postgresql"
    assert sum("pg_isready -h 127.0.0.1" in row["command"] for row in starts) == 2
    heavy = [row for row in starts if row["command"] in HEAVY]
    assert len(heavy) == 6
    for row in heavy:
        env = row["env"]
        assert env["AIW_TEST_ADMIN_URL"] == env["AIW_TENANCY_TEST_ADMIN_URL"]
        assert "@127.0.0.1:49161/" in env["AIW_TEST_ADMIN_URL"]
    assert len({row["env"]["AIW_TEST_ADMIN_URL"] for row in heavy}) == 2
    password = (Path(checkout[1]["PROBE_ROOT"]) / "password").read_text()
    assert password and password in heavy[-1]["env"]["AIW_TEST_ADMIN_URL"]
    assert password not in result.stdout + result.stderr
    assert removals(checkout) == ["c" * 64] * 2


@pytest.mark.parametrize("key", ["AIW_TEST_ADMIN_URL", "AIW_TENANCY_TEST_ADMIN_URL"])
def test_one_admin_url_serves_all_suites_without_compose(checkout, key):
    url = "postgresql+psycopg://local/test"
    result = invoke(checkout, PREPUSH_TENANCY="1", **{key: url})
    assert result.returncode == 0, result.stdout
    for row in events(checkout):
        if row["command"] in HEAVY:
            assert row["env"]["AIW_TEST_ADMIN_URL"] == row["env"]["AIW_TENANCY_TEST_ADMIN_URL"] == url
    recipe = invoke(checkout, ["/usr/bin/make", "-f", "apps/api/scripts/Makefile.tests", "tenancy-postgres-test"],
                    **{key: url})
    assert recipe.returncode == 0, recipe.stderr
    assert events(checkout)[-1]["env"]["AIW_TENANCY_TEST_ADMIN_URL"] == url
    assert not any(row["command"].startswith("docker ") for row in events(checkout))


@pytest.mark.parametrize("failure", ["create", "start"])
def test_postgres_failure_blocks_database_lanes(checkout, failure):
    result = invoke(checkout, PROBE_DOCKER_FAIL=failure)
    assert result.returncode != 0
    for lane in ("backend", "scoring", "tenancy"):
        row = next(line for line in result.stdout.splitlines() if line.startswith(lane + " "))
        assert "FAIL" in row and "daemon unavailable" in row
    commands = [row["command"] for row in events(checkout)]
    assert HEAVY.isdisjoint(commands)
    assert removals(checkout) == ([] if failure == "create" else ["c" * 64])
    assert "cleanup " not in result.stdout


def container_name(checkout):
    args = next(row["command"].split() for row in events(checkout) if row["command"].startswith("docker create "))
    return args[args.index("--name") + 1]


def removals(checkout):
    return [row["command"].split()[-1] for row in events(checkout) if row["command"].startswith("docker rm -f ")]


@pytest.mark.parametrize("failure", ["once", "rm"])
def test_cleanup_retries_and_preserves_results(checkout, failure):
    result = invoke(checkout, PROBE_DOCKER_FAIL=failure)
    name = container_name(checkout)
    assert "Only CI:" in result.stdout
    assert any(line.startswith("backend ") and "PASS" in line for line in result.stdout.splitlines())
    assert removals(checkout) == ["c" * 64] * 2
    if failure == "rm":
        assert result.returncode != 0
        assert any(line.startswith("cleanup ") and "FAIL" in line and name in line
                   for line in result.stdout.splitlines())
    else:
        assert result.returncode == 0


@pytest.mark.parametrize("action", ["create", "exec"])
def test_stop_cancels_docker_startup(checkout, action):
    result = invoke(checkout, command=command(), PROBE_STOP=action)
    assert not (Path(checkout[1]["PROBE_ROOT"]) / "docker-finished").exists()
    assert result.returncode == 128 + signal.SIGTERM
    assert "Only CI:" in result.stdout
    with pytest.raises(ProcessLookupError):
        os.kill(int((Path(checkout[1]["PROBE_ROOT"]) / "docker.pid").read_text()), 0)
    commands = [row["command"] for row in events(checkout)]
    assert HEAVY.isdisjoint(commands)
    if action == "create":
        assert not any(cmd.startswith(("docker start ", "docker port ", "docker exec ")) for cmd in commands)
    assert removals(checkout) == ["c" * 64]


@pytest.mark.parametrize("failure", ["lost", "foreign", "delayed"])
def test_lost_create_response_checks_ownership(checkout, failure):
    result = invoke(checkout, PROBE_DOCKER_FAIL=failure)
    assert result.returncode != 0 and "response lost" in result.stdout
    name = container_name(checkout)
    assert any(row["command"].startswith("docker inspect ") and name in row["command"] for row in events(checkout))
    assert removals(checkout) == ([] if failure == "foreign" else ["c" * 64])


def test_cleanup_never_targets_a_replacement_by_name(checkout):
    result = invoke(checkout)
    assert result.returncode == 0, result.stdout
    # The name can belong to another container by the time rm runs.
    assert removals(checkout) == ["c" * 64]
    for row in events(checkout):
        if row["command"].startswith(("docker start ", "docker port ", "docker exec ", "docker inspect ")):
            assert "c" * 64 in row["command"]


def test_remote_docker_with_unrelated_local_postgres_blocks_all_suites(checkout):
    result = invoke(checkout, DOCKER_HOST="ssh://remote", PROBE_DOCKER_FAIL="remote", PREPUSH_TENANCY="1")
    assert result.returncode != 0 and "loopback" in result.stdout
    assert HEAVY.isdisjoint(row["command"] for row in events(checkout))
    assert removals(checkout) == ["c" * 64]


@pytest.fixture
def role_without_createdb():
    from app.db.session import engine

    role = f"aiw_nocreatedb_{secrets.token_hex(4)}"
    with engine.begin() as conn:
        conn.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD 'sentinel'"))
    yield engine.url.set(username=role, password="sentinel").render_as_string(hide_password=False)
    with engine.begin() as conn:
        conn.execute(text(f"DROP ROLE {role}"))


@pytest.mark.parametrize("suite,failure", [
    ("tests/test_prepush.py", "unreachable"),
    ("tests_tenancy_postgres", "unreachable"),
    ("tests_tenancy_postgres", "Could not create"),
])
def test_admin_failure_hides_credentials_in_the_whole_log(suite, failure, role_without_createdb):
    url = role_without_createdb
    if failure == "unreachable":
        url = make_url(url).set(host="127.0.0.1", port=1).render_as_string(hide_password=False)
    # A separate process: importing either conftest here would change this worker's database URL.
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "AIW_"))}
    # In a fixed order, the first test uses the shared database fixture. Some tests create their own database.
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-x", "-p", "no:xdist", "-p", "no:cacheprovider", "-p", "no:randomly",
         f"apps/api/{suite}"],
        cwd=ROOT, text=True, capture_output=True, timeout=120,
        env={**env, "AIW_TEST_ADMIN_URL": url, "AIW_TENANCY_TEST_ADMIN_URL": url,
             "AIW_TEST_REQUIRE_DB": "1", "AIW_TENANCY_TEST_REQUIRE_DB": "1"},
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0 and failure in output, output
    assert "sentinel" not in output
