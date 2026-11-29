from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError


def test_workspace_restore_one_shot_guards_and_advances_version(client):
    from app.db.session import engine

    predecessor = "20261001_0001_job_trace"
    target = "20261004_0001_workspace_restore"
    database = "workspace_restore_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    script = (api_dir.parents[1] / "deploy/aws/one-shots/workspace-restore.sql").read_text()
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, predecessor)
        original_checks = inspect(db_engine).get_check_constraints("candidate_workspace_artifact_revisions")
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = 'unexpected_version'"))
        with db_engine.connect() as conn:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                conn.exec_driver_sql(script)
            conn.rollback()
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "unexpected_version"
        assert inspect(db_engine).get_check_constraints("candidate_workspace_artifact_revisions") == original_checks
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
        with db_engine.connect() as conn:
            conn.exec_driver_sql(script)
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
        checks = {row["name"]: row["sqltext"] for row in inspect(db_engine).get_check_constraints(
            "candidate_workspace_artifact_revisions"
        )}
        assert "candidate_restore" in checks["ck_candidate_workspace_revision_creation_reason"]
        assert "candidate_restore" in checks["ck_candidate_workspace_revision_attribution"]
        with db_engine.connect() as conn:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                conn.exec_driver_sql(script)
            conn.rollback()
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
