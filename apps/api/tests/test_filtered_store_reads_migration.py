from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError


def test_filtered_store_reads_one_shot_matches_migration_and_reverses(client):
    from app.db.session import engine

    predecessor = "20261012_0001_llm_linkage"
    target = "20261018_0001_filtered_reads"
    tables = ("job_runs", "audit_logs", "human_reviews")
    database = "filtered_reads_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    script = (api_dir.parents[1] / "deploy/aws/one-shots/filtered-store-reads.sql").read_text()
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, predecessor)
        before = {table: inspect(db_engine).get_indexes(table) for table in tables}
        command.upgrade(cfg, target)
        expected = {table: inspect(db_engine).get_indexes(table) for table in tables}
        command.downgrade(cfg, predecessor)

        with db_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = 'unexpected_version'"))
        with db_engine.connect() as conn:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                conn.exec_driver_sql(script)
            conn.rollback()
        assert {table: inspect(db_engine).get_indexes(table) for table in tables} == before
        with db_engine.begin() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "unexpected_version"
            conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
        with db_engine.connect() as conn:
            conn.exec_driver_sql(script)
        assert {table: inspect(db_engine).get_indexes(table) for table in tables} == expected
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
            with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                conn.exec_driver_sql(script)
            conn.rollback()
            reverse = script.split("-- Reverse", 1)[1].splitlines()[1:]
            conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
        assert {table: inspect(db_engine).get_indexes(table) for table in tables} == before
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
