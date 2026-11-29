from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
@pytest.mark.parametrize("predecessor,target,one_shot,metadata,types", [
    ("20261006_0001_org_status", "20261012_0001_llm_gateway", "llm-gateway.sql",
     dict(gateway_call_id="gateway-call", upstream_response_id="upstream-response",
          gateway_duration_ms=1441, gateway_overhead_ms=134, gateway_attempted_retries=2,
          gateway_attempted_fallbacks=0, upstream_model="vertex_ai/gemini-3.8-flash"),
     dict(gateway_call_id="VARCHAR(64)", upstream_response_id="VARCHAR(128)", upstream_model="VARCHAR(128)",
          gateway_duration_ms="INTEGER", gateway_overhead_ms="INTEGER", gateway_attempted_retries="INTEGER",
          gateway_attempted_fallbacks="INTEGER")),
    ("20261012_0001_llm_gateway", "20261012_0002_llm_hedge", "llm-hedge.sql",
     dict(hedge_role="hedge", winner=True), dict(hedge_role="VARCHAR(16)", winner="BOOLEAN")),
    ("20261104_0001_hot_json_columns", "20261107_0001_thought_heading", "llm-thought-heading.sql",
     dict(thought_heading="Revising Budget Allocation"), dict(thought_heading="VARCHAR(160)")),
])
def test_call_metadata_migration_preserves_rows_and_reverses(client, deployment, predecessor, target, one_shot, metadata, types):
    from app.db.session import engine
    from scripts.check_migration_head import repo_heads

    database = "llm_gateway_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    script = (api_dir.parents[1] / "deploy/aws/one-shots" / one_shot).read_text() if deployment == "one_shot" else None
    try:
        assert len(repo_heads()) == 1
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, predecessor)
        old_columns = {column["name"] for column in inspect(db_engine).get_columns("llm_call_records")}
        old_indexes = inspect(db_engine).get_indexes("llm_call_records")
        with db_engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO llm_call_records (id, tenant_id, agent_type, provider, model_id_called, "
                "model_id_served, purpose, request_fingerprint, request_params, raw_response_body, latency_ms, created_at) "
                "VALUES ('old', 'tenant_a', 'evaluator', 'litellm', 'model', 'alias', 'score_dimension', "
                "'fingerprint', '{}', 'retained-body', 1600, now())"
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
            assert {column["name"] for column in inspect(db_engine).get_columns("llm_call_records")} == old_columns
            with db_engine.begin() as conn:
                conn.execute(text("UPDATE alembic_version SET version_num = :version"), {"version": predecessor})
            with db_engine.connect() as conn:
                conn.exec_driver_sql(script)
        columns = {column["name"]: column for column in inspect(db_engine).get_columns("llm_call_records")}
        assert set(columns) - old_columns == set(metadata)
        for name in metadata:
            assert columns[name]["nullable"] is True
            assert columns[name]["default"] is None
        assert {name: str(columns[name]["type"]) for name in metadata} == types
        assert inspect(db_engine).get_indexes("llm_call_records") == old_indexes
        with db_engine.begin() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == target
            row = conn.execute(text("SELECT * FROM llm_call_records WHERE id = 'old'")).mappings().one()
            assert {name: row[name] for name in metadata} == dict.fromkeys(metadata)
            assert row["raw_response_body"] == "retained-body"
            assignments = ", ".join(f"{name} = :{name}" for name in metadata)
            conn.execute(text(f"UPDATE llm_call_records SET {assignments} WHERE id = 'old'"), metadata)
            row = conn.execute(text("SELECT * FROM llm_call_records WHERE id = 'old'")).mappings().one()
            assert {name: row[name] for name in metadata} == metadata
        if deployment == "alembic":
            command.downgrade(cfg, predecessor)
        else:
            with db_engine.connect() as conn:
                with pytest.raises(DBAPIError, match=f"alembic_version was not {predecessor}"):
                    conn.exec_driver_sql(script)
                conn.rollback()
                reverse = script.split("-- Reverse", 1)[1].splitlines()[1:]
                conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in reverse))
        assert {column["name"] for column in inspect(db_engine).get_columns("llm_call_records")} == old_columns
        assert inspect(db_engine).get_indexes("llm_call_records") == old_indexes
        with db_engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
            assert conn.scalar(text("SELECT raw_response_body FROM llm_call_records WHERE id = 'old'")) == "retained-body"
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()
