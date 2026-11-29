"""Exercise the real worker database lifecycle without exhausting shared locks."""
import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest


ROOT = Path(__file__).resolve().parents[3]


def test_database_is_migrated_and_private():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import text
    from app.db.session import engine

    cfg = Config(str(ROOT / "apps/api/alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "apps/api/alembic"))
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")).startswith("aiw_test_")
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == ScriptDirectory.from_config(cfg).get_current_head()


BOOTSTRAP_PROBE = r"""
import json, os, time
from pathlib import Path
import pytest
from sqlalchemy import create_engine, text
from alembic import command

OUTPUT = Path(os.environ["AIW_BOOTSTRAP_PROBE"])

@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if not hasattr(config, "workerinput"):
        return
    upgrade = command.upgrade
    def observed(*args, **kwargs):
        start = time.monotonic_ns()
        try:
            return upgrade(*args, **kwargs)
        finally:
            (OUTPUT / (os.environ["PYTEST_XDIST_WORKER"] + ".json")).write_text(json.dumps({
                "start": start, "end": time.monotonic_ns(), "pid": os.getpid(),
                "database": os.environ["AIW_DATABASE_URL"].rsplit("/", 1)[-1],
            }))
    command.upgrade = observed

@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    if hasattr(session.config, "workerinput"):
        path = OUTPUT / (os.environ["PYTEST_XDIST_WORKER"] + ".json")
        record = json.loads(path.read_text())
        engine = create_engine(os.environ["AIW_DATABASE_URL"])
        try:
            with engine.connect() as connection:
                record["connected_database"] = connection.scalar(text("SELECT current_database()"))
                record["head"] = connection.scalar(text("SELECT version_num FROM alembic_version"))
            path.write_text(json.dumps(record))
        finally:
            engine.dispose()
        return
    engine = create_engine(os.environ["AIW_TEST_ADMIN_URL"])
    try:
        with engine.connect() as connection:
            databases = connection.execute(text(
                "SELECT datname FROM pg_database WHERE datname ~ :pattern"
            ), {"pattern": "^aiw_test_[A-Za-z0-9]+_" + str(os.getpid()) + "_"}).scalars().all()
        assert not databases, "xdist controller created an unused migrated database: " + str(databases)
    finally:
        engine.dispose()
"""


def run_bootstrap_probe(folder: Path, workers: int):
    (folder / "bootstrap_probe.py").write_text(BOOTSTRAP_PROBE)
    env = {**os.environ, "AIW_DATABASE_OWNER_URL": "postgresql+psycopg://unused:unused@127.0.0.1:1/unused", "AIW_BOOTSTRAP_PROBE": str(folder),
           "AIW_TEST_ADMIN_URL": os.environ.get("AIW_TEST_ADMIN_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo"),
           "AIW_TEST_REQUIRE_DB": "1", "OPENBLAS_NUM_THREADS": "1",
           "PYTHONPATH": str(folder) + os.pathsep + os.environ.get("PYTHONPATH", "")}
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-p", "bootstrap_probe", "-n", str(workers), "-q",
        str(Path(__file__).resolve()) + "::test_database_is_migrated_and_private",
    ], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    windows = sorted((json.loads(path.read_text()) for path in folder.glob("gw*.json")), key=lambda row: row["start"])
    return result, windows


def test_xdist_controller_has_no_database_and_worker_migrations_do_not_overlap(tmp_path):
    result, windows = run_bootstrap_probe(tmp_path, 2)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(windows) == 2
    assert len({row["database"] for row in windows}) == 2
    assert all(row["connected_database"] == row["database"] and row["head"] for row in windows)
    assert all(left["end"] <= right["start"] for left, right in zip(windows, windows[1:]))


def test_bootstrap_lock_blocks_another_setup_and_releases_after_failure():
    from database_bootstrap import bootstrap_connection

    url = os.environ.get("AIW_TEST_ADMIN_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo")
    first_entered, second_attempted, second_entered, release = (Event() for _ in range(4))

    def failing_setup():
        with bootstrap_connection(url):
            first_entered.set()
            assert release.wait(10)
            raise ValueError("synthetic migration failure")

    def next_setup():
        second_attempted.set()
        with bootstrap_connection(url):
            second_entered.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(failing_setup)
        try:
            assert first_entered.wait(60), "bootstrap lock is held by another test run on this server"
            second = pool.submit(next_setup)
            assert second_attempted.wait(10)
            assert not second_entered.wait(0.2)
        finally:
            release.set()
        with pytest.raises(ValueError, match="synthetic migration failure"):
            first.result(timeout=10)
        second.result(timeout=10)
    assert second_entered.is_set()
