from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_org_status_defaults_existing_rows_to_active_and_checks_values(client, deployment):
    from app.db.session import engine

    predecessor = "20261004_0002_feedback_assistant"
    target = "20261006_0001_org_status"
    database = "org_status_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    script = (api_dir.parents[1] / "deploy/aws/one-shots/organization-status.sql").read_text()
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, predecessor)
        with db_engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO organizations (id,slug,name,kind,created_at,updated_at) "
                "VALUES ('old','old','Old','customer',now(),now())"
            ))
        if deployment == "alembic":
            command.upgrade(cfg, target)
        else:
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE alembic_version SET version_num = 'unexpected_version'"))
            with db_engine.connect() as conn:
                with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                    conn.exec_driver_sql(script)
                conn.rollback()
            assert "status" not in {column["name"] for column in inspect(db_engine).get_columns("organizations")}
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
            with db_engine.connect() as conn:
                conn.exec_driver_sql(script)
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
            assert conn.scalar(text("SELECT status FROM organizations WHERE id = 'old'")) == "active"
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE organizations SET status = 'archived' WHERE id = 'old'"))
        with pytest.raises(IntegrityError):
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE organizations SET status = 'deleted' WHERE id = 'old'"))
        with pytest.raises(IntegrityError):
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE organizations SET status = NULL WHERE id = 'old'"))
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
