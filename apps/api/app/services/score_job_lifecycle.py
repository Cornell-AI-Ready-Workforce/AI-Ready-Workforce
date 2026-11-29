"""Score stage persistence, operational reads, locks, and failure callbacks."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, update

from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.services.export_serialization import without_confidence_fields
from app.services.llm_call_records import llm_usage_diagnostics_for_session


class ScoringInputUnavailableError(RuntimeError):
    pass


def _score_job_session_id(job: JobRunModel) -> str | None:
    """The session id a score job targets, or None when it isn't a score job."""
    if job.job_type != "score":
        return None
    raw_session_id = job.request_payload.get("session_id") if isinstance(job.request_payload, dict) else None
    if raw_session_id is None:
        return None
    try:
        return str(UUID(str(raw_session_id)))
    except (TypeError, ValueError):
        return None


def _lock_score_session_for_job(db: Any, job: JobRunModel) -> str | None:
    """Acquire the session row lock for a score job's terminal write.

    GLOBAL LOCK ORDER: **SESSION before JOB** (finding R5-1). The permanent-
    failure path clears the session's pending scoring input while marking the job
    ``failed_permanent`` — a session write — and it also CAS-guards the job row
    (``_worker_still_owns_job``, a ``SELECT … FOR UPDATE`` on ``job_runs``). If
    those two locks are taken job-then-session here while
    ``finalize_score_attempt`` takes them session-then-job, PostgreSQL can
    deadlock. Take the session lock FIRST so both paths agree on the order.
    Returns the locked session id (None when the score job has no resolvable
    session — nothing to lock). No-op DB-level lock on SQLite.
    """
    session_id = _score_job_session_id(job)
    if session_id is None:
        return None
    db.execute(
        select(SessionModel.id).where(SessionModel.id == session_id).with_for_update()
    ).scalar_one_or_none()
    return session_id


def _clear_pending_scoring_input_for_failed_score_job(
    db: Any,
    job: JobRunModel,
    completed: datetime,
) -> bool:
    session_id = _score_job_session_id(job)
    if session_id is None:
        return False
    session_row = db.get(SessionModel, session_id)
    if session_row is None:
        return False
    policy = session_row.policy if isinstance(session_row.policy, dict) else {}
    if bool(policy.get("raw_content_opt_in", False)):
        return False
    if session_row.final_response in (None, ""):
        return False
    session_row.final_response = None
    session_row.updated_at = completed
    return True


def _persist_score_job_stage(job: JobRunModel, stage: str) -> None:
    from app.services.jobs import JOB_TYPES, _now

    if stage not in JOB_TYPES["score"].candidate_stages:
        raise ValueError("score_job_stage_invalid")
    now = _now()
    with get_session_for_tenant(job.tenant_id) as db:
        updated = db.execute(
            update(JobRunModel)
            .where(JobRunModel.id == job.id)
            .where(JobRunModel.tenant_id == job.tenant_id)
            .where(JobRunModel.job_type == "score")
            .where(JobRunModel.status == "running")
            .where(JobRunModel.attempt_count == job.attempt_count)
            .values(result_payload={"stage": stage}, updated_at=now)
        )
        if updated.rowcount != 1:
            db.rollback()
            raise RuntimeError("score_attempt_superseded")
        db.commit()


def _score_job_result_session_id(row: JobRunModel, result_payload: dict[str, Any]) -> str | None:
    raw_session_id = result_payload.get("session_id")
    if raw_session_id is None and row.target_type == "session":
        raw_session_id = row.target_id
    if raw_session_id is None and isinstance(row.request_payload, dict):
        raw_session_id = row.request_payload.get("session_id")
    try:
        return str(UUID(str(raw_session_id)))
    except (TypeError, ValueError):
        return None


def _score_job_served_result(result_payload: dict[str, Any], *, terminal: bool) -> dict[str, Any]:
    """GET /v1/jobs/{id}/result serves no model confidence at any depth (AGENTS.md).

    job_runs.result keeps the stored value: the operator candidate-data.zip exports it as stored.
    """
    return without_confidence_fields(result_payload)


def _score_job_operational_metadata(row: JobRunModel, result_payload: dict[str, Any]) -> dict[str, Any]:
    if row.status != "completed":
        return result_payload
    session_id = _score_job_result_session_id(row, result_payload)
    if session_id is None:
        return result_payload
    return {
        **result_payload,
        "llm_usage": llm_usage_diagnostics_for_session(
            tenant_id=row.tenant_id,
            session_id=session_id,
        ).model_dump(mode="json"),
    }


def _check_score_input_before_requeue(db: Any, job: JobRunModel) -> None:
    session_id = _lock_score_session_for_job(db, job)
    if session_id is not None:
        session_row = db.get(SessionModel, session_id)
        if session_row is not None and session_row.final_response is None:
            raise ScoringInputUnavailableError


def _terminalize_score_runs_before_retry_exhausted(job: JobRunModel) -> None:
    from app.services.score_run import terminalize_orphan_score_runs

    terminalize_orphan_score_runs(tenant_id=job.tenant_id, job_id=job.id)


def _clear_score_input_after_terminal_fields(db: Any, job: JobRunModel, completed: datetime) -> None:
    from app.services.steps_checkpoint_store import clear
    session_id = _score_job_session_id(job)
    if session_id is not None:
        clear(db, tenant_id=job.tenant_id, session_id=session_id, job_id=job.id)
    if _clear_pending_scoring_input_for_failed_score_job(db, job, completed):
        assert job.result_payload is not None
        job.result_payload["pending_scoring_input_cleared"] = True
