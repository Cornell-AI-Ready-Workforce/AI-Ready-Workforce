from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_llm_linkage_upgrade_and_downgrade_preserve_calls(client, deployment):
    from app.db.session import engine

    predecessor = "20261012_0002_llm_hedge"
    target = "20261012_0001_llm_linkage"
    linkage = {"assistant_turn_id", "request_message_id", "step_index", "tool_invocation_id"}
    index_name = "ix_llm_call_records_session_turn"
    database = "llm_linkage_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    script = (api_dir.parents[1] / "deploy/aws/one-shots/llm-linkage.sql").read_text() if deployment == "one_shot" else None
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, predecessor)
        with db_engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO llm_call_records "
                "(id,tenant_id,agent_type,provider,model_id_called,model_id_served,purpose,"
                "request_fingerprint,request_params,raw_response_body,latency_ms,created_at) "
                "VALUES ('old','tenant','assistant','test','test','test','candidate_assistant',"
                "'fingerprint','{}','{}',1,now())"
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
            assert not linkage & {column["name"] for column in inspect(db_engine).get_columns("llm_call_records")}
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
            with db_engine.connect() as conn:
                conn.exec_driver_sql(script)
        columns = {column["name"]: column for column in inspect(db_engine).get_columns("llm_call_records")}
        assert all(columns[name]["nullable"] for name in linkage)
        indexes = {index["name"]: index for index in inspect(db_engine).get_indexes("llm_call_records")}
        assert indexes[index_name]["column_names"] == ["session_id", "assistant_turn_id"]
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
            assert conn.execute(text("SELECT assistant_turn_id, request_message_id, step_index, tool_invocation_id FROM llm_call_records WHERE id = 'old'")).one() == (None, None, None, None)
        with db_engine.begin() as conn:
            conn.execute(text("UPDATE llm_call_records SET assistant_turn_id='turn', request_message_id='message', step_index=2, tool_invocation_id='tool' WHERE id='old'"))
        if deployment == "alembic":
            command.downgrade(cfg, predecessor)
        else:
            with db_engine.connect() as conn:
                with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                    conn.exec_driver_sql(script)
                conn.rollback()
                reverse = script.split("-- Reverse", 1)[1].splitlines()[1:]
                conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
        assert not linkage & {column["name"] for column in inspect(db_engine).get_columns("llm_call_records")}
        assert index_name not in {index["name"] for index in inspect(db_engine).get_indexes("llm_call_records")}
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
            assert conn.scalar(text("SELECT raw_response_body FROM llm_call_records WHERE id='old'")) == "{}"
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
