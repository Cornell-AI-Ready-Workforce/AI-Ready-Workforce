"""Alembic and the guarded production one-shot preserve calls and forced RLS in both directions."""

from alembic import command
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.models.model_calls import LLMCallRecordModel
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

__all__ = ["plane"]
PREDECESSOR = "20261115_0001_score_promotions"
TARGET = "20261113_0001_call_metrics"
FIELDS = {
    "first_chunk_ms": "INTEGER",
    "first_output_ms": "INTEGER",
    "cached_tokens": "INTEGER",
    "reasoning_tokens": "INTEGER",
    "stage": "VARCHAR(32)",
}


def test_call_metrics_one_shot_refuses_judge_checkpoints(plane):
    revision = "20261111_0001_judge_checkpoints"
    command.upgrade(plane.cfg, revision)
    before = {column["name"] for column in inspect(plane.engine).get_columns("llm_call_records")}
    script = (ONE_SHOTS_DIR / "llm-call-metrics.sql").read_text()
    with plane.engine.connect() as conn:
        with pytest.raises(DBAPIError, match=f"alembic_version was not {PREDECESSOR}"):
            conn.exec_driver_sql(script)
        conn.rollback()
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == revision
    assert {column["name"] for column in inspect(plane.engine).get_columns("llm_call_records")} == before


@pytest.mark.parametrize("deployment", ["alembic", "one_shot"])
def test_call_metrics_upgrade_and_downgrade_preserve_calls_and_rls(plane, deployment):
    command.upgrade(plane.cfg, PREDECESSOR)
    with plane.engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO llm_call_records (id,tenant_id,agent_type,provider,model_id_called,
            model_id_served,purpose,request_fingerprint,request_params,raw_response_body,latency_ms,created_at)
            VALUES ('old','tenant','assistant','test','test','test','candidate_assistant',
            'fingerprint','{}','{}',1000,now())""")
        )
    script = (ONE_SHOTS_DIR / "llm-call-metrics.sql").read_text()
    if deployment == "alembic":
        command.upgrade(plane.cfg, TARGET)
    else:
        with plane.engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num='unexpected'"))
        with plane.engine.connect() as conn:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {PREDECESSOR}"):
                conn.exec_driver_sql(script)
            conn.rollback()
        assert not set(FIELDS) & {c["name"] for c in inspect(plane.engine).get_columns("llm_call_records")}
        with plane.engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num=:v"), {"v": PREDECESSOR})
        with plane.engine.connect() as conn:
            conn.exec_driver_sql(script)
    columns = {c["name"]: c for c in inspect(plane.engine).get_columns("llm_call_records")}
    for name, expected_type in FIELDS.items():
        assert columns[name]["nullable"] and str(columns[name]["type"]) == expected_type
        model_column = LLMCallRecordModel.__table__.c[name]
        assert model_column.nullable and str(model_column.type) == expected_type
        assert model_column.info == {"export": False}
    with plane.engine.connect() as conn:
        assert conn.execute(
            text(
                "SELECT first_chunk_ms,first_output_ms,cached_tokens,reasoning_tokens,stage "
                "FROM llm_call_records WHERE id='old'"
            )
        ).one() == (None, None, None, None, None)
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
        assert conn.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid='llm_call_records'::regclass"))
    with plane.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE llm_call_records SET first_chunk_ms=10,first_output_ms=20,cached_tokens=0,"
                "reasoning_tokens=3,stage='repair'"
            )
        )
    if deployment == "alembic":
        command.downgrade(plane.cfg, PREDECESSOR)
    else:
        with plane.engine.connect() as conn:
            with pytest.raises(DBAPIError, match=f"alembic_version was not {PREDECESSOR}"):
                conn.exec_driver_sql(script)
            conn.rollback()
            lines = script.split("-- Reverse", 1)[1].splitlines()[1:]
            conn.exec_driver_sql("\n".join(line.removeprefix("-- ") for line in lines))
    assert not set(FIELDS) & {c["name"] for c in inspect(plane.engine).get_columns("llm_call_records")}
    with plane.engine.connect() as conn:
        assert conn.scalar(text("SELECT raw_response_body FROM llm_call_records WHERE id='old'")) == "{}"
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == PREDECESSOR
        assert conn.scalar(text("SELECT relforcerowsecurity FROM pg_class WHERE oid='llm_call_records'::regclass"))
