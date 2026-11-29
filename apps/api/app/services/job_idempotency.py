"""Insert a job once per idempotency key; `uq_job_runs_idempotency` enforces it."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Row, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.jobs import JobRunModel


def insert_job_once(db: Session, **values: Any) -> Row | None:
    """Insert the job and return None, or return (id, created_at) of the job that holds its key.

    The conflict target is only the idempotency index, so any other integrity error still raises.
    """
    inserted = db.scalar(
        insert(JobRunModel)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["idempotency_scope", "idempotency_key"],
            index_where=JobRunModel.idempotency_key.is_not(None),
        )
        .returning(JobRunModel.id)
    )
    if inserted is not None:
        return None
    return db.execute(
        select(JobRunModel.id, JobRunModel.created_at)
        .where(JobRunModel.idempotency_scope == values["idempotency_scope"])
        .where(JobRunModel.idempotency_key == values["idempotency_key"])
    ).one()
