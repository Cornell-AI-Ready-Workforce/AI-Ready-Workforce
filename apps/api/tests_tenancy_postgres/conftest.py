"""Conftest for the Postgres-only tenancy test harness.

This suite is intentionally siblings with ``apps/api/tests/``. It is **not**
collected by ``make test`` — the top-level ``pyproject.toml`` testpaths only
include ``apps/api/tests``. Run this suite via ``make tenancy-postgres-test``
or ``uv run --extra dev pytest apps/api/tests_tenancy_postgres``.

The harness:

* Connects to a Postgres admin URL (defaulting to the dev container at
  ``localhost:5433``) and creates an ephemeral per-session test database.
* Applies all Alembic migrations from empty.
* Creates a ``aiw_app_test`` runtime role and grants it DML on the
  migrated schema (mirroring how the Phase 1.5 ``aiw_app`` role will
  receive grants — the test role still has no special privileges).
* Drops the database at the end of the session.

The harness applies the RLS migrations and verifies the full isolation path:
a fresh DB, applied migrations, a non-owner runtime role, request-scoped
``set_config`` plumbing, and forced RLS policies over TENANT_OWNED tables.
"""

from __future__ import annotations

import os
import secrets
import socket
import sys
from collections.abc import Iterator
from typing import NoReturn
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError


# Collection imports app modules (which construct Settings) before the
# session-scoped ``migrated_database_url`` fixture runs. Settings now requires
# AIW_DATABASE_URL (no silent SQLite default), and CI runs this suite with the
# var unset, so pin a placeholder here at import time. It uses the sqlite tmp
# prefix that ``migrated_database_url`` swaps for the ephemeral Postgres URL
# before any DB work; it is never connected to.
os.environ.setdefault(
    "AIW_DATABASE_URL",
    f"sqlite+pysqlite:////tmp/aiw_test_tenancy_{secrets.token_hex(8)}.db",
)
# litellm's import runs load_dotenv() in DEV mode, leaking the repo root .env /
# apps/api/.env into this process and making AIW_* defaults flaky. PRODUCTION
# is litellm's switch to skip dotenv loading; must precede any app import.
os.environ["LITELLM_MODE"] = "PRODUCTION"
os.environ["AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"] = "cornell.edu"

_ADMIN_URL_ENV = "AIW_TENANCY_TEST_ADMIN_URL"
_DEFAULT_ADMIN_URL = "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo"
_REQUIRE_DB_ENV = "AIW_TENANCY_TEST_REQUIRE_DB"
_RUNTIME_ROLE = "aiw_app_test"
_RUNTIME_PASSWORD = "aiw_app_test"


def _admin_url() -> str:
    return os.environ.get(_ADMIN_URL_ENV, _DEFAULT_ADMIN_URL)


def _db_required() -> bool:
    """True when an unavailable tenancy DB must FAIL rather than skip.

    CI sets ``AIW_TENANCY_TEST_REQUIRE_DB`` so a missing/unreachable Postgres
    can't silently skip the entire RLS isolation suite into a false green
    (rule 6 — expose, don't hide). Local runs leave it unset and keep the
    dev-friendly skip when you forgot ``make db-up``.
    """
    return os.environ.get(_REQUIRE_DB_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _db_unavailable(reason: str) -> NoReturn:
    if _db_required():
        pytest.fail(
            f"{reason} ({_REQUIRE_DB_ENV} is set, so an unavailable tenancy DB "
            f"is a hard failure, not a skip)", pytrace=False
        )
    pytest.skip(reason)


def _postgres_reachable(url: str) -> bool:
    """Cheap pre-flight before we try to connect — saves a confusing traceback."""
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def _replace_database(url: str, database: str) -> str:
    """Return ``url`` with its path component replaced by ``/database``."""
    parsed = urlparse(url)
    return urlunparse(parsed._replace(path=f"/{database}"))


def _replace_credentials(url: str, user: str, password: str) -> str:
    parsed = urlparse(url)
    netloc = f"{user}:{password}@{parsed.hostname}"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "tenancy: tests that exercise tenant isolation primitives"
    )
    config.addinivalue_line(
        "markers", "postgres: tests that require a live Postgres connection"
    )


@pytest.fixture(scope="session")
def postgres_admin_url() -> str:
    """Admin URL used to create/drop the ephemeral test DB and roles."""
    url = _admin_url()
    if not _postgres_reachable(url):
        _db_unavailable(
            f"Postgres unreachable at {urlparse(url).hostname}. Start the dev container with "
            f"`make db-up` or override {_ADMIN_URL_ENV}."
        )
    return url


@pytest.fixture(scope="session")
def ephemeral_database_url(postgres_admin_url: str) -> Iterator[str]:
    """Create a fresh Postgres database for the session and drop it at teardown.

    Yields a SQLAlchemy URL pointing at the new database, owned by the same
    role as the admin URL (so Alembic migrations have full DDL access).
    """
    # reclaim_stale_databases owns this name shape after a killed run.
    db_name = f"aiw_test_tenancy_{os.getpid()}_{secrets.token_hex(4)}"
    admin_engine = create_engine(postgres_admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    except SQLAlchemyError:
        # Report outside the exception handler so pytest cannot include the original URL.
        failed = True
    else:
        failed = False
    finally:
        admin_engine.dispose()
    if failed:
        _db_unavailable(f"Could not create ephemeral DB on {urlparse(postgres_admin_url).hostname}. "
                        f"Check {_ADMIN_URL_ENV} and CREATE DATABASE privileges.")

    test_url = _replace_database(postgres_admin_url, db_name)
    try:
        yield test_url
    finally:
        teardown_engine = create_engine(
            postgres_admin_url, isolation_level="AUTOCOMMIT", future=True
        )
        try:
            with teardown_engine.connect() as conn:
                # Terminate stragglers before DROP, otherwise Postgres refuses.
                conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": db_name},
                )
                conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        finally:
            teardown_engine.dispose()


@pytest.fixture(scope="session")
def migrated_database_url(ephemeral_database_url: str) -> str:
    """Apply all Alembic migrations to the ephemeral DB and return its URL."""
    # Configure env vars before importing app modules so that
    # app.core.config.get_settings() picks up the test database URL the first
    # time it is called inside Alembic env.py.
    required_env = {
        "AIW_DATABASE_URL": ephemeral_database_url,
        "AIW_BOOTSTRAP_TOKEN": "aiw-bootstrap-tenancy-test",
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "litellm",
        "AIW_LITELLM_BASE_URL": "https://litellm.local/v1",
        "AIW_LITELLM_API_KEY": "sk-tenancy-test",
    }
    current_database_url = os.environ.get("AIW_DATABASE_URL")
    if (
        current_database_url
        and current_database_url != ephemeral_database_url
        and current_database_url.startswith("sqlite+pysqlite:////tmp/aiw_test_")
    ):
        os.environ["AIW_DATABASE_URL"] = ephemeral_database_url
    for key, value in required_env.items():
        os.environ.setdefault(key, value)
    if os.environ["AIW_DATABASE_URL"] != ephemeral_database_url:
        # If a previous test session already pinned AIW_DATABASE_URL,
        # the test would silently run against the wrong DB. Refuse loudly.
        pytest.fail(
            "AIW_DATABASE_URL points to a different database. Unset the variable before running."
        )

    # Drop any cached settings that may have read a stale DB URL.
    from app.core.config import get_settings  # noqa: WPS433  (deferred import is intentional)
    get_settings.cache_clear()

    # Drive Alembic programmatically so we don't need a subprocess.
    from alembic import command
    from alembic.config import Config

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    api_dir = os.path.join(repo_root, "apps", "api")
    alembic_ini = os.path.join(api_dir, "alembic.ini")
    cfg = Config(alembic_ini)
    # Alembic resolves script_location relative to the cwd or the ini file's
    # location; programmatic invocation can run from anywhere, so pin the
    # absolute path explicitly.
    cfg.set_main_option("script_location", os.path.join(api_dir, "alembic"))
    cfg.set_main_option("sqlalchemy.url", ephemeral_database_url)
    # Alembic env.py prepends apps/api to sys.path; make sure it is also visible
    # to the current process so model imports work.
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    # One migration holds thousands of locks, and eight at once can fill the server lock table.
    from tests.database_bootstrap import bootstrap_connection

    with bootstrap_connection(_admin_url()):
        command.upgrade(cfg, "head")
    return ephemeral_database_url


@pytest.fixture(scope="session")
def runtime_role_url(migrated_database_url: str) -> str:
    """Create the ``aiw_app_test`` role, grant DML, return a URL using it.

    This mirrors how Phase 1.5 will provision the production ``aiw_app``
    runtime role: separate from the migration owner, no superuser, no
    BYPASSRLS, with grants on the migrated schema only.
    """
    # Role names are controlled internally — safe to interpolate. We avoid
    # bind parameters inside the DO block because PL/pgSQL does not accept
    # SQLAlchemy parameter substitution at parse time.
    create_role_sql = f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{_RUNTIME_ROLE}'
            ) THEN
                CREATE ROLE "{_RUNTIME_ROLE}" LOGIN PASSWORD '{_RUNTIME_PASSWORD}';
            ELSE
                ALTER ROLE "{_RUNTIME_ROLE}" WITH LOGIN PASSWORD '{_RUNTIME_PASSWORD}';
            END IF;
        END
        $$;
    """
    # Roles belong to the server, and two workers that alter one role at the same time
    # fail with "tuple concurrently updated". The advisory lock is per database, so
    # every worker takes it in the shared admin database.
    admin_engine = create_engine(_admin_url(), future=True)
    try:
        with admin_engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:role))"), {"role": _RUNTIME_ROLE})
            conn.execute(text(create_role_sql))
    finally:
        admin_engine.dispose()
    owner_engine = create_engine(migrated_database_url, future=True)
    try:
        with owner_engine.begin() as conn:
            conn.execute(
                text(f'GRANT USAGE ON SCHEMA public TO "{_RUNTIME_ROLE}"')
            )
            conn.execute(
                text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE "
                    f"ON ALL TABLES IN SCHEMA public TO \"{_RUNTIME_ROLE}\""
                )
            )
            conn.execute(
                text(
                    f"GRANT USAGE, SELECT ON ALL SEQUENCES "
                    f"IN SCHEMA public TO \"{_RUNTIME_ROLE}\""
                )
            )
            conn.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    f"GRANT SELECT, INSERT, UPDATE, DELETE "
                    f"ON TABLES TO \"{_RUNTIME_ROLE}\""
                )
            )
            # Mirror provision_runtime_role.py: the evidence stream is
            # append-only (WS10 A2), so the runtime role loses UPDATE/DELETE on
            # event_logs after the blanket grant.
            conn.execute(
                text(f'REVOKE UPDATE, DELETE ON event_logs FROM "{_RUNTIME_ROLE}"')
            )
            conn.execute(
                text(
                    "REVOKE UPDATE, DELETE ON platform_operator_audit_logs "
                    f'FROM "{_RUNTIME_ROLE}"'
                )
            )
            conn.execute(text(f'REVOKE DELETE ON operator_api_keys FROM "{_RUNTIME_ROLE}"'))
            conn.execute(
                text(
                    "REVOKE UPDATE, DELETE ON candidate_workspace_artifact_revisions "
                    f'FROM "{_RUNTIME_ROLE}"'
                )
            )
            conn.execute(
                text(f'REVOKE UPDATE, DELETE ON scenario_revisions FROM "{_RUNTIME_ROLE}"')
            )
            conn.execute(
                text(
                    "GRANT EXECUTE ON FUNCTION "
                    "purge_candidate_workspace_revision_content(TEXT, TEXT) "
                    f'TO "{_RUNTIME_ROLE}"'
                )
            )
    finally:
        owner_engine.dispose()
    return _replace_credentials(migrated_database_url, _RUNTIME_ROLE, _RUNTIME_PASSWORD)


@pytest.fixture()
def owner_engine(migrated_database_url: str) -> Iterator[Engine]:
    """Engine connected as the migration owner — full DDL/DML privileges."""
    engine = create_engine(migrated_database_url, future=True)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def runtime_engine(runtime_role_url: str) -> Iterator[Engine]:
    """Engine connected as ``aiw_app_test`` — DML-only, no DDL.

    Phase 1.5 will use the equivalent production role to enforce RLS.
    """
    engine = create_engine(runtime_role_url, future=True)
    try:
        yield engine
    finally:
        engine.dispose()
