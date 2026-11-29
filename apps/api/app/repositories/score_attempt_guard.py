"""Attempt ownership at the session-locked score publication boundary."""

from typing import Any
from sqlalchemy import select
from app.models.jobs import JobRunModel


def guard_job_attempt(db: Any, run: Any, tenant_id: str) -> None:
    from app.repositories.sql_store import ScoreAttemptSupersededError

    if run.job_id is not None:
        locked_attempt = db.execute(
            select(JobRunModel.attempt_count)
            .where(JobRunModel.tenant_id == tenant_id)
            .where(JobRunModel.id == run.job_id)
            .with_for_update()
        ).scalar_one_or_none()
        if (
            locked_attempt is None
            or run.job_attempt is None
            or int(locked_attempt) != int(run.job_attempt)
        ):
            raise ScoreAttemptSupersededError(
                f"score run {run.id} was produced by job {run.job_id} attempt "
                f"{run.job_attempt}, but that job is now on attempt "
                f"{locked_attempt} (or its row is gone) — a lease reclaim "
                "superseded this attempt"
            )
