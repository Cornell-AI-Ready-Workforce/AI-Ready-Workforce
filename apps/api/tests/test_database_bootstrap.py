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
ADMIN_URL = os.environ.get("AIW_TEST_ADMIN_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo")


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
import json, logging, os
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
        (OUTPUT / (os.environ["PYTEST_XDIST_WORKER"] + ".json")).touch()
        return upgrade(*args, **kwargs)
    command.upgrade = observed

@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    if hasattr(session.config, "workerinput"):
        path = OUTPUT / (os.environ["PYTEST_XDIST_WORKER"] + ".json")
        record = {"migrated": path.exists(), "database": os.environ["AIW_DATABASE_URL"].rsplit("/", 1)[-1],
                  "log_level": logging.getLogger().getEffectiveLevel()}
        engine = create_engine(os.environ["AIW_DATABASE_URL"])
        try:
            with engine.connect() as connection:
                record["connected_database"] = connection.scalar(text("SELECT current_database()"))
                record["head"] = connection.scalar(text("SELECT version_num FROM alembic_version"))
                record["templates"] = connection.execute(text(
                    "SELECT datname FROM pg_database WHERE datname = :name"
                ), {"name": session.config.workerinput["run_template"]}).scalars().all()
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
           "AIW_TEST_ADMIN_URL": ADMIN_URL,
           "AIW_TEST_REQUIRE_DB": "1", "OPENBLAS_NUM_THREADS": "1",
           "PYTHONPATH": str(folder) + os.pathsep + os.environ.get("PYTHONPATH", "")}
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-p", "bootstrap_probe", "-n", str(workers), "-q",
        str(Path(__file__).resolve()) + "::test_database_is_migrated_and_private",
    ], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    return result, [json.loads(path.read_text()) for path in folder.glob("gw*.json")]


def test_xdist_parent_directory_names_supported_command():
    result = subprocess.run([
        sys.executable, "-m", "pytest", "-n", "1", "apps", "--ignore=apps/api/tests_tenancy_postgres",
        "-k", "test_database_is_migrated_and_private", "-q",
    ], cwd=ROOT, capture_output=True, text=True, timeout=60)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "pytest -n 4 apps/api/tests" in output, output


def test_xdist_run_migrates_once_and_drops_its_template(tmp_path):
    from sqlalchemy import text
    from app.db.session import engine

    result, workers = run_bootstrap_probe(tmp_path, 2)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len({row["database"] for row in workers}) == 2
    assert all(row["connected_database"] == row["database"] and row["head"] for row in workers)
    assert sorted(row["migrated"] for row in workers) == [False, True]
    # A difference would let the log level of a test depend on its worker.
    assert workers[0]["log_level"] == workers[1]["log_level"]
    [template] = {name for row in workers for name in row["templates"]}
    with engine.connect() as connection:
        assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": template})


def test_drop_run_template_preserves_longer_pid():
    from database_bootstrap import bootstrap_connection, drop_run_template
    from sqlalchemy import text

    template = f"aiw_test_template_{os.getpid()}_feedface"
    other = f"aiw_test_template_{os.getpid()}4_feedface"
    with bootstrap_connection(ADMIN_URL) as connection:
        connection.execute(text(f'CREATE DATABASE "{template}"'))
        try:
            connection.execute(text(f'CREATE DATABASE "{other}"'))
            try:
                drop_run_template(connection, template)
                remaining = connection.execute(
                    text("SELECT datname FROM pg_database WHERE datname IN (:template, :other)"),
                    {"template": template, "other": other},
                ).scalars().all()
                assert remaining == [other]
            finally:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{other}"'))
        finally:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{template}"'))


def test_failed_migration_leaves_no_template():
    from database_bootstrap import bootstrap_connection, create_migrated_database
    from sqlalchemy import text

    database, template = (f"aiw_test_{kind}_{os.getpid()}_feedface" for kind in ("failed", "template"))

    def fail():
        raise ValueError("synthetic migration failure")

    with bootstrap_connection(ADMIN_URL) as connection:
        try:
            with pytest.raises(ValueError, match="synthetic migration failure"):
                create_migrated_database(connection, database, fail, template)
            assert not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": template})
        finally:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))


def test_bootstrap_lock_blocks_another_setup_and_releases_after_failure():
    from database_bootstrap import bootstrap_connection

    first_entered, second_attempted, second_entered, release = (Event() for _ in range(4))

    def failing_setup():
        with bootstrap_connection(ADMIN_URL):
            first_entered.set()
            assert release.wait(10)
            raise ValueError("synthetic migration failure")

    def next_setup():
        second_attempted.set()
        with bootstrap_connection(ADMIN_URL):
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
