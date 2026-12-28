"""Check the live concurrent builds and the transactional Alembic migration."""
from datetime import datetime, timezone
import os
import shutil
import subprocess

from alembic import command
import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.session import engine
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot
from tests.job_rollout_fixtures import census_database, migration_owner, seed_job


PRIOR = "20261218_0001_result_per_run"
TARGET = "20261225_0001_queue_indexes"


def _state(plane):
    with plane.engine.connect() as conn:
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        indexes = conn.execute(text("""
            SELECT pg_get_indexdef(indexrelid) FROM pg_index
            WHERE indrelid = 'job_runs'::regclass AND indisvalid
              AND indexrelid::regclass::text LIKE 'ix_job_runs_queue_%' ORDER BY 1
        """)).scalars().all()
        return revision, indexes


def test_queue_index_upgrade_and_reverse():
    with census_database(engine.url, PRIOR) as plane:
        with plane.engine.begin() as conn:
            job_id = seed_job(conn, "tenant_a", "completed", datetime.now(timezone.utc))
        command.upgrade(plane.cfg, TARGET)
        expected = _state(plane)
        assert expected[0] == TARGET and len(expected[1]) == 2
        command.downgrade(plane.cfg, PRIOR)
        assert _state(plane) == (PRIOR, [])
        with migration_owner(plane, ["job_runs"]) as url:
            def apply(name):
                apply_schema_one_shot(database_url=url, filename=f"queue-indexes{name}.sql")

            apply("-failures")
            with pytest.raises(psycopg.Error, match="missing or INVALID"):
                apply("")
            apply("-cancel")
            apply("-drop-invalid")
            apply("-completed")
            apply("")
            assert _state(plane) == expected
            with pytest.raises(psycopg.Error, match="requires"):
                apply("-drop-invalid")
            apply("-reverse")
            assert _state(plane) == (PRIOR, [])
        with plane.engine.connect() as conn:
            assert conn.scalar(text("SELECT status FROM job_runs WHERE id = :id"), {"id": job_id}) == "completed"


def test_queue_build_refuses_wrong_revision_before_either_index():
    with census_database(engine.url, "20261217_0001_tryout_keys") as plane:
        for name in ("failures", "completed"):
            with pytest.raises(psycopg.Error, match=PRIOR):
                apply_schema_one_shot(database_url=plane.url, filename=f"queue-indexes-{name}.sql")
            assert _state(plane) == ("20261217_0001_tryout_keys", [])


def test_queue_check_rejects_wrong_keys_includes_and_predicates():
    with census_database(engine.url, PRIOR) as plane:
        for name in ("failures", "completed"):
            apply_schema_one_shot(database_url=plane.url, filename=f"queue-indexes-{name}.sql")
        for name, definition in (
            ("failures", "(status, tenant_id) WHERE status IN ('running', 'failed_permanent')"),
            ("failures", "(tenant_id, status) WHERE status = 'running'"),
            ("completed", "(tenant_id, completed_at, updated_at) INCLUDE (job_type) WHERE status = 'completed'"),
            ("completed", "(tenant_id, completed_at, updated_at) INCLUDE (job_type, created_at)"),
        ):
            index = f"ix_job_runs_queue_{name}"
            with plane.engine.begin() as conn:
                conn.exec_driver_sql(f"DROP INDEX {index}")
                conn.exec_driver_sql(f"CREATE INDEX {index} ON job_runs {definition}")
            with pytest.raises(psycopg.Error, match="definition"):
                apply_schema_one_shot(database_url=plane.url, filename="queue-indexes.sql")
            assert _state(plane)[0] == PRIOR
            with plane.engine.begin() as conn:
                conn.exec_driver_sql(f"DROP INDEX {index}")
            apply_schema_one_shot(database_url=plane.url, filename=f"queue-indexes-{name}.sql")


@pytest.mark.parametrize(("stage", "revision"), [("drop-invalid", PRIOR), ("reverse", TARGET)])
def test_queue_drops_reject_unrelated_index_before_any_drop(stage, revision):
    with census_database(engine.url, revision) as plane:
        with plane.engine.begin() as conn:
            conn.exec_driver_sql("DROP INDEX IF EXISTS ix_job_runs_queue_failures")
            conn.exec_driver_sql("CREATE TABLE unrelated AS SELECT 1 AS k UNION ALL SELECT 1")
        with plane.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if stage == "drop-invalid":
                # A failed concurrent unique build leaves a real invalid index.
                with pytest.raises(IntegrityError):
                    conn.exec_driver_sql("CREATE UNIQUE INDEX CONCURRENTLY ix_job_runs_queue_failures ON unrelated(k)")
            else:
                conn.exec_driver_sql("CREATE INDEX ix_job_runs_queue_failures ON unrelated(k)")
        with plane.engine.connect() as conn:
            valid = conn.scalar(text("""
                SELECT indisvalid FROM pg_index WHERE indexrelid = 'public.ix_job_runs_queue_failures'::regclass
            """))
            assert valid is (stage == "reverse")
        before = _state(plane)
        with pytest.raises(psycopg.Error, match="job_runs"):
            apply_schema_one_shot(database_url=plane.url, filename=f"queue-indexes-{stage}.sql")
        assert _state(plane) == before
        with plane.engine.connect() as conn:
            assert conn.scalar(text("SELECT to_regclass('public.ix_job_runs_queue_failures') IS NOT NULL"))


@pytest.mark.skipif(shutil.which("psql") is None and not os.environ.get("CI"), reason="psql is not installed")
def test_queue_psql_stops_on_wrong_revision_and_missing_index():
    with census_database(engine.url, "20261217_0001_tryout_keys") as plane:
        db = make_url(plane.url)

        def run(name):
            result = subprocess.run(
                ["psql", "-X", "-w", "-d", str(db.set(drivername="postgresql")._replace(password=None)),
                 "-f", str(ONE_SHOTS_DIR / f"queue-indexes{name}.sql")],
                env={**os.environ, "PGPASSWORD": db.password or ""},
                capture_output=True, text=True, timeout=30,
            )
            assert result.returncode == 3, result.stderr
            return result.stderr

        for name in ("-failures", "-completed"):
            assert PRIOR in run(name)
        assert _state(plane)[1] == []
        command.upgrade(plane.cfg, PRIOR)
        assert "missing or INVALID" in run("")
        assert _state(plane) == (PRIOR, [])
