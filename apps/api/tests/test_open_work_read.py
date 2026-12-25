"""Only idle deployments can return to resting capacity."""

from datetime import timedelta

from alembic import command
import psycopg
import pytest
from sqlalchemy import text

from job_rollout_fixtures import migration_owner
from latency_census_fixtures import LatencySeed
from rubric_backfill_fixtures import plane
from scripts.apply_schema_one_shot import apply_schema_one_shot

__all__ = ["plane"]


def test_open_work_refuses_jobs_and_recent_activity_under_rls(plane):
    command.upgrade(plane.cfg, "head")
    tenant = "synthetic"
    with plane.engine.begin() as conn:
        seed = LatencySeed(conn)
        seed.now -= timedelta(hours=1)
        session = seed.session_for(tenant)
        job = seed.job(tenant, "pending", attempts=0, job_type="session_timebox_sweep")
    tables = (
        "job_runs", "event_logs", "candidate_workspace_messages", "candidate_workspace_artifact_revisions",
        "candidate_workspace_tool_invocations",
    )
    with migration_owner(plane, tables) as url:
        def check():
            apply_schema_one_shot(database_url=url, filename="open-work-read.sql")

        check()
        for kind, status in (
            ("score", "pending"), ("annotate_segments", "running"), ("feedback_chat_reply", "pending"),
            ("research_export", "running"), ("export", "retrying"),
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
