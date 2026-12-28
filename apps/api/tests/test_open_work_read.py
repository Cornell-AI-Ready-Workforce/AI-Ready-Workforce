"""Only idle deployments can return to resting capacity."""

from datetime import timedelta

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from diagnostic_census_fixtures import DiagnosticSeed
from job_rollout_fixtures import migration_owner
from latency_census_fixtures import LatencySeed
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]

OWNER_TABLES = (
    "sessions", "job_runs", "event_logs", "candidate_workspace_messages", "candidate_workspace_artifact_revisions",
    "candidate_workspace_tool_invocations",
)


def test_open_work_refuses_jobs_and_recent_activity_under_rls(plane):
    command.upgrade(plane.cfg, "head")
    tenant = "synthetic"
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        seed.now -= timedelta(hours=1)
        session = seed.session_for(tenant)
        job = seed.job(tenant, "pending", attempts=0, job_type="session_timebox_sweep")
    with migration_owner(plane, OWNER_TABLES) as url:
        def check():
            apply_schema_one_shot(database_url=url, filename="open-work-read.sql")

        check()
        with plane.engine.connect() as conn:
            assert not conn.scalar(text("""
                SELECT EXISTS (SELECT FROM pg_constraint WHERE conrelid = 'public.sessions'::regclass
                               AND conname = 'open_work_session_coverage')
            """))
        for kind, status in (
            ("score", "pending"), ("annotate_segments", "running"), ("feedback_chat_reply", "pending"),
            ("research_export", "running"), ("export", "retrying"),
            ("generate", "running"),
        ):
            with plane.engine.begin() as conn:
                conn.execute(text("UPDATE job_runs SET job_type=:kind, status=:status WHERE id=:id"),
                             dict(kind=kind, status=status, id=job))
            with pytest.raises(psycopg.Error, match="jobs outstanding"):
                check()
        with plane.engine.begin() as conn:
            conn.execute(text("UPDATE job_runs SET status='completed' WHERE id=:id"), dict(id=job))
        check()
        with plane.engine.begin() as conn:
            conn.execute(text("UPDATE sessions SET updated_at=now() WHERE id=:id"), dict(id=session))
        with pytest.raises(psycopg.Error, match="session activity"):
            check()
        with plane.engine.begin() as conn:
            conn.execute(text("UPDATE sessions SET updated_at=created_at WHERE id=:id"), dict(id=session))
            LatencySeed(conn).reply(tenant, session, {})
        with pytest.raises(psycopg.Error, match="session activity"):
            check()


def test_open_work_refuses_unregistered_recent_session(plane, capsys):
    command.upgrade(plane.cfg, "head")
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        seed.now -= timedelta(hours=1)
        seed.session_for("registered")
        seed.job("registered", "running", job_type="assessment_autorevoke")
        # A stale estimate agrees with the registry count even though a session is missing.
        conn.exec_driver_sql("ANALYZE sessions, job_runs")
        seed.now += timedelta(hours=1)
        seed.session_for("outside_registry", register=False)
    capsys.readouterr()
    with migration_owner(plane, OWNER_TABLES) as url:
        with pytest.raises(psycopg.Error, match="session coverage") as error:
            apply_schema_one_shot(database_url=url, filename="open-work-read.sql")
    output = capsys.readouterr().out
    assert "open-work: tenants checked=1" in output
    assert "open-work: coverage table=sessions counted=1 estimate=1" in output
    assert "open-work: coverage table=job_runs counted=1 estimate=1" in output
    assert "outside_registry" not in output + str(error.value)


@pytest.mark.parametrize("activity", ["score", "tool", "message", "artifact-revision"])
def test_recent_activity_on_an_old_session_blocks_scale_rest(plane, activity):
    command.upgrade(plane.cfg, "head")
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        seed.now -= timedelta(hours=1)
        session = seed.session_for("synthetic")
    apply_schema_one_shot(database_url=plane.url, filename="open-work-read.sql")
    with plane.engine.begin() as conn:
        seed = DiagnosticSeed(conn)
        if activity == "score":
            seed.score_run("synthetic", session)
        elif activity == "tool":
            seed.tool("synthetic", session, seed.identity(), 1)
        elif activity == "message":
            conn.execute(text("""INSERT INTO candidate_workspace_messages
                (message_id, tenant_id, session_id, role, body, metadata, seq, created_by_actor, created_at)
                VALUES (:id, 'synthetic', :session, 'candidate', '', '{}', 1, 'candidate', :at)"""),
                dict(id=seed.identity(), session=session, at=seed.now))
        else:
            seed.artifact("synthetic", session)
    with pytest.raises(psycopg.Error, match="session activity"):
        apply_schema_one_shot(database_url=plane.url, filename="open-work-read.sql")
