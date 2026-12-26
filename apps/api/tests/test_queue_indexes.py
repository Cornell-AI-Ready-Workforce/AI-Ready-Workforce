"""Check the live concurrent builds and the transactional Alembic migration."""
from datetime import datetime, timezone

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from app.db.session import engine
from scripts.apply_schema_one_shot import apply_schema_one_shot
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
