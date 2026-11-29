"""The job idempotency index: Alembic and one-shot parity, the duplicate guard, and the reverse."""
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services.org_directory import ensure_organization

ROOT = Path(__file__).resolve().parents[3]
PREDECESSOR, TARGET = "20261110_0001_rubric_writes", "20261110_0002_job_idempotency"
INDEX_SQL = "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_job_runs_idempotency'"


def _migration():
    spec = importlib.util.spec_from_file_location(
        "job_idempotency_migration", ROOT / "apps/api/alembic/versions/20261110_0002_job_idempotency.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _one_shot():
    script = (ROOT / "deploy/aws/one-shots/job-idempotency.sql").read_text()
    forward, reverse = script.split("-- Reverse", 1)
    forward = forward.replace("BEGIN;\n", "", 1).rsplit("COMMIT;", 1)[0]
    reverse = "\n".join(line.removeprefix("-- ") for line in reverse.splitlines()[1:]
                        if line not in {"-- BEGIN;", "-- COMMIT;"})
    return forward, reverse


def _job(tenant_id, key, scope=None):
    now = datetime.now(timezone.utc)
    job_id = str(uuid4())
    return dict(id=job_id, tenant_id=tenant_id, created_by="user", job_type="export", target_type="session",
                target_id=job_id, status="completed", request_payload={}, attempt_count=1, max_attempts=3,
                idempotency_scope=scope or f"{tenant_id}:export", idempotency_key=key,
                created_at=now, updated_at=now)


def test_one_shot_guard_repeats_the_migration_guard():
    forward, _ = _one_shot()
    guard = forward.split("-- Begin Guard\n", 1)[1].split("-- End Guard", 1)[0]
    assert guard.strip() == _migration().DUPLICATE_GUARD_SQL.strip()


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_index_refuses_duplicates_unchanged_then_builds_and_reverses(client, deployment):
    migration = _migration()
    forward, reverse = _one_shot()
    assert migration.down_revision == PREDECESSOR

    def run(sql):
        # The production runner's call: psycopg sends the file with no parameters, so RAISE keeps its %.
        connection.connection.driver_connection.execute(sql, prepare=False)

    def upgrade():
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
        else:
            run(forward)

    rows = [_job("tenant_a", "a-dup"), _job("tenant_a", "a-dup"), _job("tenant_a", "a-dup"),
            _job("tenant_b", "b-dup"), _job("tenant_b", "b-dup"),
            _job("tenant_a", "a-dup", scope="tenant_a:generate"),
            _job("tenant_a", None), _job("tenant_a", None)]
    owner = "job_idempotency_migration_" + uuid4().hex
    for tenant_id in ("tenant_a", "tenant_b"):
        ensure_organization(tenant_id)
    with SessionLocal() as db:
        connection = db.connection()
        expected_index = connection.scalar(text(INDEX_SQL))
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": PREDECESSOR})
        connection.execute(JobRunModel.__table__.insert(), rows)
        connection.execute(text(f"CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS"))
        connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {owner}"))
        connection.execute(text(f"ALTER TABLE job_runs OWNER TO {owner}"))
        connection.execute(text(f"GRANT SELECT ON organizations TO {owner}"))
        connection.execute(text(f"GRANT SELECT, UPDATE ON alembic_version TO {owner}"))
        connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        assert connection.execute(text(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (False, False)
        if deployment == "one_shot":
            with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"), connection.begin_nested():
                connection.execute(text("UPDATE alembic_version SET version_num = 'wrong'"))
                run(forward)

        with pytest.raises((DBAPIError, psycopg.Error), match=(
            r"uq_job_runs_idempotency refused: 2 idempotency keys each have more than one job \(5 jobs\)\. "
            r"Nothing changed\.")), connection.begin_nested():
            upgrade()
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREDECESSOR
        assert connection.scalar(text(INDEX_SQL)) is None
        assert connection.scalar(text("SELECT current_setting('app.current_tenant_id')")) == ""
        connection.execute(text("RESET ROLE"))
        ids = [row["id"] for row in rows]
        assert connection.scalar(text("SELECT count(*) FROM job_runs WHERE id = ANY(:ids)"), {"ids": ids}) == len(rows)

        # The owner resolves the duplicates; the test drops its extra rows to model that.
        extra = [rows[1]["id"], rows[2]["id"], rows[4]["id"]]
        connection.execute(text("DELETE FROM job_runs WHERE id = ANY(:ids)"), {"ids": extra})
        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        upgrade()
        if deployment == "one_shot":
            assert connection.scalar(text("SHOW lock_timeout")) == "5s"
            assert connection.scalar(text("SHOW statement_timeout")) == "1min"
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
        connection.execute(text("RESET ROLE"))
        assert connection.scalar(text(INDEX_SQL)) == expected_index
        with pytest.raises(IntegrityError, match="uq_job_runs_idempotency"), connection.begin_nested():
            connection.execute(JobRunModel.__table__.insert(), [_job("tenant_a", "a-dup")])
        connection.execute(JobRunModel.__table__.insert(), [_job("tenant_a", None), _job("tenant_b", "a-dup")])

        connection.execute(text(f"SET LOCAL ROLE {owner}"))
        if deployment == "alembic":
            with Operations.context(MigrationContext.configure(connection)):
                migration.downgrade()
        else:
            run(reverse)
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREDECESSOR
        assert connection.scalar(text(INDEX_SQL)) is None
        assert connection.scalar(text(
            "SELECT relforcerowsecurity FROM pg_class WHERE oid = 'job_runs'::regclass")) is True
        db.rollback()


@pytest.mark.parametrize("plane", ["isolated_owner", "shared_bypass"])
def test_guard_counts_each_duplicate_key_once(client, plane):
    # isolated_owner: no organizations row, Alembic binds the tenant. shared_bypass: a superuser sees every row.
    migration = _migration()
    tenant = "tenant_isolated_" + uuid4().hex[:8] if plane == "isolated_owner" else "tenant_a"
    for tenant_id in (("tenant_a",) if plane == "isolated_owner" else ("tenant_a", "tenant_b")):
        ensure_organization(tenant_id)
    owner = "job_idempotency_plane_" + uuid4().hex
    config = Config()
    config.attributes["migration_tenant_id"] = tenant if plane == "isolated_owner" else None
    with SessionLocal() as db:
        connection = db.connection()
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
        connection.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": PREDECESSOR})
        connection.execute(JobRunModel.__table__.insert(), [_job(tenant, "dup"), _job(tenant, "dup")])
        if plane == "isolated_owner":
            connection.execute(text(f"CREATE ROLE {owner} NOSUPERUSER NOBYPASSRLS"))
            connection.execute(text(f"GRANT USAGE, CREATE ON SCHEMA public TO {owner}"))
            connection.execute(text(f"ALTER TABLE job_runs OWNER TO {owner}"))
            connection.execute(text(f"GRANT SELECT ON organizations TO {owner}"))
            connection.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))
            connection.execute(text(f"SET LOCAL ROLE {owner}"))
        else:
            assert connection.scalar(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")) is True
        with pytest.raises(DBAPIError, match=(
            r"refused: 1 idempotency keys each have more than one job \(2 jobs\)\. Nothing changed\.")):
            with Operations.context(MigrationContext.configure(
                    connection, environment_context=SimpleNamespace(config=config))):
                migration.upgrade()
        db.rollback()
