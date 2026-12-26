"""Seed persisted jobs for the database rollout tests."""

from contextlib import contextmanager
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.rubric_backfill_fixtures import API_DIR


def seed_job(conn, tenant, status, updated, lease=None):
    job_id = uuid4().hex
    conn.execute(text("""
        INSERT INTO job_runs
            (id, tenant_id, created_by, job_type, target_type, target_id, status,
             request_payload, attempt_count, max_attempts, created_at, updated_at, lease_expires_at)
        VALUES (:id, :tenant, 'seed', 'generate', 'probe', 'probe', :status,
                '{}'::json, 1, 3, :updated, :updated, :lease)
    """), dict(id=job_id, tenant=tenant, status=status, updated=updated, lease=lease))
    return job_id


JOB_DATABASE_REVISIONS = (
    "20261209_0001_job_status_checks", "20261209_0002_job_attempt_rules", "20261209_0003_dispatch_summary",
)


def revision_refusal(predecessors):
    accepted = (
        *predecessors, *JOB_DATABASE_REVISIONS,
        "20261217_0001_tryout_keys",
        "20261218_0001_result_per_run",
        "20261225_0001_queue_indexes",
    )
    return "alembic_version was not one of " + ", ".join(accepted) + " before this one-shot"


@contextmanager
def census_database(admin_url, revision):
    name = "job_census_" + uuid4().hex
    admin = create_engine(make_url(admin_url).set(database="postgres"), isolation_level="AUTOCOMMIT")
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    from types import SimpleNamespace

    with admin.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    engine = create_engine(url)
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    cfg.attributes["database_url_override"] = url
    try:
        command.upgrade(cfg, revision)
        yield SimpleNamespace(engine=engine, url=url, cfg=cfg)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
        admin.dispose()


@contextmanager
def migration_owner(plane, tables, *, owns_dispatch_function=False):
    """Run the real one-shot as the table owner, with forced RLS still in effect."""
    role = "job_rollout_" + uuid4().hex
    with plane.engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        conn.exec_driver_sql(f"GRANT USAGE, CREATE ON SCHEMA public TO {role}")
        conn.exec_driver_sql(f"GRANT SELECT ON organizations, tenant_public_profiles, job_dispatch_summary TO {role}")
        conn.exec_driver_sql(f"GRANT SELECT ON sessions, score_runs TO {role}")
        conn.exec_driver_sql(f"GRANT SELECT, UPDATE ON alembic_version TO {role}")
        for table in tables:
            conn.exec_driver_sql(f"ALTER TABLE public.{table} OWNER TO {role}")
        if owns_dispatch_function:
            conn.exec_driver_sql(f"ALTER FUNCTION public.refresh_job_dispatch_summary() OWNER TO {role}")
    url = make_url(plane.url).update_query_dict({"options": f"-crole={role}"}).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one() == (
                False, False,
            )
            if "job_runs" in tables:
                assert conn.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid = 'job_runs'::regclass"))
                assert conn.scalar(text("SELECT count(*) FROM job_runs")) == 0
        yield url
    finally:
        engine.dispose()
        with plane.engine.begin() as conn:
            conn.exec_driver_sql(f"REASSIGN OWNED BY {role} TO CURRENT_USER")
            conn.exec_driver_sql(f"DROP OWNED BY {role}")
            conn.exec_driver_sql(f"DROP ROLE {role}")
