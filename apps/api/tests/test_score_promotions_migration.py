"""The promotion migration round-trips before the current repository head."""

from alembic import command
import psycopg
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from rubric_backfill_fixtures import digests, plane, plane as alembic_plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot
from scripts.check_migration_head import repo_heads

__all__ = ["plane", "alembic_plane"]
PREDECESSOR = "20261111_0001_judge_checkpoints"
TARGET = "20261115_0001_score_promotions"
CALL_METRICS = "20261113_0001_call_metrics"
ONE_SHOT = "score-promotions.sql"


def _catalog(plane):
    queries = {
        "columns": """SELECT table_name,column_name,data_type,character_maximum_length,is_nullable,column_default,
            datetime_precision,collation_name,udt_name
            FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position""",
        "constraints": """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid),contype FROM pg_constraint
            WHERE connamespace='public'::regnamespace ORDER BY 1,2""",
        "indexes": """SELECT tablename,indexname,indexdef FROM pg_indexes
            WHERE schemaname='public' ORDER BY 1,2""",
        "rls": """SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class
            WHERE relnamespace='public'::regnamespace AND relkind='r' ORDER BY 1""",
        "policies": """SELECT tablename,policyname,permissive,roles,cmd,qual,with_check FROM pg_policies
            WHERE schemaname='public' ORDER BY 1,2""",
        "grants": """SELECT table_name,grantee,privilege_type,is_grantable FROM information_schema.role_table_grants
            WHERE table_schema='public' ORDER BY 1,2,3""",
        "versions": "SELECT version_num FROM alembic_version ORDER BY 1",
    }
    with plane.engine.connect() as conn:
        return {key: conn.execute(text(query)).all() for key, query in queries.items()}


def test_score_promotions_one_shot_matches_alembic_and_allows_call_metrics(plane, alembic_plane):
    for database in (plane, alembic_plane):
        command.upgrade(database.cfg, PREDECESSOR)
    with plane.engine.begin() as conn:
        for role in ("aiw_app", "aiw_app_test"):
            if not conn.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:r)"), {"r": role}):
                conn.execute(text(f'CREATE ROLE "{role}" NOSUPERUSER NOBYPASSRLS'))
    before = _catalog(plane)
    command.upgrade(alembic_plane.cfg, TARGET)
    apply_schema_one_shot(database_url=plane.url, filename=ONE_SHOT)
    actual = _catalog(plane)
    assert actual == _catalog(alembic_plane)
    assert actual["versions"] == [(TARGET,)]
    assert ("score_promotions", True, True) in actual["rls"]
    grants = set(actual["grants"])
    assert {("score_promotions", role, privilege, "NO") for role in ("aiw_app", "aiw_app_test")
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")} <= grants
    assert {row[1] for row in actual["constraints"] if row[0] == "score_promotions" and row[3] in {"p", "f"}} == {
        "score_promotions_pkey", "fk_score_promotions_session", "fk_score_promotions_prior_run",
        "fk_score_promotions_promoted_run",
    }
    assert {row[1] for row in actual["indexes"] if row[0] == "score_promotions"} == {
        "score_promotions_pkey", "ix_score_promotions_tenant_id",
    }
    assert {(row[1], row[4]) for row in actual["policies"] if row[0] == "score_promotions"} == {
        ("tenant_select", "SELECT"), ("tenant_insert", "INSERT"),
        ("tenant_update", "UPDATE"), ("tenant_delete", "DELETE"),
    }
    command.upgrade(alembic_plane.cfg, CALL_METRICS)
    apply_schema_one_shot(database_url=plane.url, filename="llm-call-metrics.sql")
    assert _catalog(plane) == _catalog(alembic_plane)

    sql = (ONE_SHOTS_DIR / ONE_SHOT).read_text()
    reverse = "\n".join(line.removeprefix("-- ") for line in sql.split("-- Reverse", 1)[1].splitlines()[1:])
    with plane.engine.connect() as conn:
        with pytest.raises(DBAPIError, match=f"alembic_version was not {TARGET}"):
            conn.exec_driver_sql(reverse)
        conn.rollback()
    assert _catalog(plane) == _catalog(alembic_plane)
    command.downgrade(plane.cfg, TARGET)
    with plane.engine.connect() as conn:
        conn.exec_driver_sql(reverse)
    assert _catalog(plane) == before
    assert "score_promotions" not in inspect(plane.engine).get_table_names()


@pytest.mark.parametrize("revision,versions", [
    ("20261110_0003_assignment_modes", ["20261110_0003_assignment_modes"]),
    (CALL_METRICS, [CALL_METRICS]),
    (PREDECESSOR, []),
    (PREDECESSOR, [PREDECESSOR, "another-head"]),
])
def test_score_promotions_one_shot_refuses_wrong_heads_without_changes(plane, revision, versions):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        conn.execute(text("DELETE FROM alembic_version"))
        for version in versions:
            conn.execute(text("INSERT INTO alembic_version VALUES (:version)"), {"version": version})
    before, rows = _catalog(plane), digests(plane)
    with pytest.raises(psycopg.Error, match=f"alembic_version was not {PREDECESSOR}"):
        apply_schema_one_shot(database_url=plane.url, filename=ONE_SHOT)
    assert _catalog(plane) == before
    assert digests(plane) == rows


def test_score_promotions_round_trip_and_current_head(plane):
    command.upgrade(plane.cfg, PREDECESSOR)
    assert "score_promotions" not in inspect(plane.engine).get_table_names()
    command.upgrade(plane.cfg, TARGET)
    with plane.engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
        assert conn.execute(
            text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'score_promotions'::regclass")
        ).one() == (True, True)
    command.downgrade(plane.cfg, PREDECESSOR)
    assert "score_promotions" not in inspect(plane.engine).get_table_names()
    command.upgrade(plane.cfg, "head")
    heads = repo_heads()
    assert len(heads) == 1
    with plane.engine.connect() as conn:
        assert {conn.scalar(text("SELECT version_num FROM alembic_version"))} == heads
