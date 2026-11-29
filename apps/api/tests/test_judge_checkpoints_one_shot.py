"""Production checkpoint DDL equals Alembic, including forced RLS and runtime grants."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
import psycopg
import pytest
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[3]
PRIOR = "20261110_0003_assignment_modes"
TARGET = "20261111_0001_judge_checkpoints"


def schema(connection):
    tables = "('score_runs','steps_judge_checkpoints')"
    queries = {
        "columns": f"""SELECT table_name,column_name,data_type,character_maximum_length,is_nullable,column_default
            FROM information_schema.columns WHERE table_schema='public' AND table_name IN {tables}
            ORDER BY table_name,ordinal_position""",
        "constraints": """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid IN ('score_runs'::regclass,'steps_judge_checkpoints'::regclass) ORDER BY 1,2""",
        "indexes": f"""SELECT tablename,indexname,indexdef FROM pg_indexes
            WHERE schemaname='public' AND tablename IN {tables} ORDER BY 1,2""",
        "rls": """SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class
            WHERE oid IN ('score_runs'::regclass,'steps_judge_checkpoints'::regclass) ORDER BY 1""",
        "policies": f"""SELECT tablename,policyname,permissive,roles,cmd,qual,with_check FROM pg_policies
            WHERE schemaname='public' AND tablename IN {tables} ORDER BY 1,2""",
        "grants": """SELECT grantee,privilege_type FROM information_schema.role_table_grants
            WHERE table_schema='public' AND table_name='steps_judge_checkpoints' ORDER BY 1,2""",
    }
    return {key: connection.execute(text(query)).all() for key, query in queries.items()}


def test_one_shot_matches_alembic_and_refuses_wrong_heads_before_ddl(client):
    sql = (ROOT / "deploy/aws/one-shots/judge-checkpoints.sql").read_text()
    forward = sql.replace("BEGIN;\n", "", 1).rsplit("COMMIT;", 1)[0]
    spec = importlib.util.spec_from_file_location("judge_checkpoints_migration",
        ROOT / "apps/api/alembic/versions/20261111_0001_judge_checkpoints.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == PRIOR
    from app.db.session import engine
    name = "checkpoint_one_shot_" + uuid4().hex[:12]
    admin = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    target = create_engine(engine.url.set(database=name))
    config = Config(str(ROOT / "apps/api/alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "apps/api/alembic"))
    config.attributes["database_url_override"] = target.url.render_as_string(hide_password=False)
    created = False
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        created = True
        command.upgrade(config, PRIOR)
        with target.connect() as connection:
            owner = "checkpoint_owner_" + uuid4().hex
            connection.execute(text(f'CREATE ROLE "{owner}" NOSUPERUSER NOBYPASSRLS'))
            for role in ("aiw_app", "aiw_app_test"):
                if not connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"), {"role": role}):
                    connection.execute(text(f'CREATE ROLE "{role}" NOSUPERUSER NOBYPASSRLS'))
            connection.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO "{owner}"'))
            connection.execute(text(f'ALTER TABLE score_runs OWNER TO "{owner}"'))
            connection.execute(text(f'GRANT REFERENCES ON sessions,job_runs TO "{owner}"'))
            connection.execute(text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON alembic_version TO "{owner}"'))
            connection.execute(text(f'SET LOCAL ROLE "{owner}"'))
            assert connection.execute(text("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")).one() == (False, False)
            with connection.begin_nested() as comparison:
                with Operations.context(MigrationContext.configure(connection, environment_context=SimpleNamespace(config=config))):
                    migration.upgrade()
                expected = schema(connection)
                comparison.rollback()

            def run():
                connection.connection.driver_connection.execute(forward, prepare=False)

            for versions in ([], ["wrong"], [PRIOR, "another-head"]):
                with pytest.raises(psycopg.Error, match=f"alembic_version was not {PRIOR}"), connection.begin_nested():
                    connection.execute(text("DELETE FROM alembic_version"))
                    for version in versions:
                        connection.execute(text("INSERT INTO alembic_version VALUES (:version)"), {"version": version})
                    run()
                assert connection.scalar(text("SELECT to_regclass('steps_judge_checkpoints')")) is None
                assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name='score_runs' AND column_name='judge_checkpoint_provenance'")) == 0
            run()
            assert schema(connection) == expected
            grants = set(expected["grants"])
            assert {(role, privilege) for role in ("aiw_app", "aiw_app_test")
                    for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")} <= grants
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
            assert connection.scalar(text("SHOW lock_timeout")) == "5s"
            assert connection.scalar(text("SHOW statement_timeout")) == "1min"
            connection.rollback()
    finally:
        target.dispose()
        if created:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()
