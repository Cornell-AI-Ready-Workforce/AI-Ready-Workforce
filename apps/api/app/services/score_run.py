"""ScoreRun provenance service (Phase 1.9; WS10 A3 append-only).

Records one row per scoring attempt. Re-scoring **always inserts** a new run
(append-only across runs — ADR 0006 extended by ADR 0012 D25). A completed
attempt atomically flips prior runs for the session to ``is_current=False``;
a running attempt is inserted with ``is_current=False`` and is promoted (or
marked failed) later via :func:`complete_score_run`, so a failed attempt never
displaces the last successful current result.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.db.router import get_session_for_tenant
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.schemas.contracts import ScoreResult
from app.schemas.score_protocols import (
    STEPS_CONFIDENCE,
    STEPS_NEEDS_HUMAN_REVIEW,
    ScoreRunMode,
    StepsSessionRecord,
    steps_scores,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RubricProvenance:
    """Identity of the exact rubric row frozen into a scored session."""

    rubric_record_id: str
    version: str
    owner_tenant_id: str | None


def _serialize_run(row: ScoreRunModel) -> dict[str, Any]:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "session_id": row.session_id,
        "scorer_version": row.scorer_version,
        "rubric_record_id": row.rubric_record_id,
        "rubric_version": row.rubric_version,
        "rubric_owner_tenant_id": row.rubric_owner_tenant_id,
        "assessment_template_id": row.assessment_template_id,
        "status": row.status,
        "is_current": row.is_current,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "input_stream_position": row.input_stream_position,
        "model_id_served": row.model_id_served,
        "mode": row.mode,
        "reviewer_key_present": row.reviewer_key_present,
        "job_id": row.job_id,
        "job_attempt": row.job_attempt,
    }


def record_score_run(
    *,
    tenant_id: str,
    session_id: str,
    scorer_version: str,
    rubric: RubricProvenance,
    assessment_template_id: str | None = None,
    status: str = "completed",
    is_current: bool = True,
    input_stream_position: int | None = None,
    model_id_served: str | None = None,
    mode: str = "live",
    reviewer_key_present: bool = False,
    job_id: str | None = None,
    job_attempt: int | None = None,
    job_claim: JobRunModel | None = None,
    event_rows: list[dict] | None = None,
) -> dict[str, Any]:
    """Always insert a new score-run row and return its serialized form.

    When ``is_current`` is True the insert atomically flips prior runs for the
    session to ``is_current=False`` (the ``running`` boundary insert passes
    ``is_current=False`` so it does not displace the current result until it
    completes via :func:`complete_score_run`).
    """
    now = datetime.now(timezone.utc)
    with get_session_for_tenant(tenant_id) as db:
        receipt = None
        if job_claim is not None:
            if (job_claim.tenant_id != tenant_id or job_claim.target_id != session_id
                    or job_claim.id != job_id or job_claim.attempt_count != job_attempt or event_rows is None):
                raise RuntimeError("score_attempt_superseded")
            from app.services.steps_checkpoint_store import freeze_job_event_boundaries
            receipt = freeze_job_event_boundaries(db, job_claim, event_rows)
        if is_current:
            db.execute(
                update(ScoreRunModel)
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.session_id == session_id)
                .values(is_current=False)
            )
        row = ScoreRunModel(
            id=str(uuid4()),
            tenant_id=tenant_id,
            session_id=session_id,
            scorer_version=scorer_version,
            rubric_record_id=rubric.rubric_record_id,
            rubric_version=rubric.version,
            rubric_owner_tenant_id=rubric.owner_tenant_id,
            assessment_template_id=assessment_template_id,
            status=status,
            is_current=is_current,
            created_at=now,
            input_stream_position=input_stream_position,
            model_id_served=model_id_served,
            mode=mode,
            reviewer_key_present=reviewer_key_present,
            job_id=job_id,
            job_attempt=job_attempt,
            judge_checkpoint_provenance=receipt,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        result = _serialize_run(row)
        if receipt is not None:
            result["event_boundaries"] = receipt["event_boundaries"]
        return result


# The score_results columns a version row takes from its ScoreResult; the row sets the rest.
_VERSION_RESULT_COLUMNS = (
    "objective_metrics",
    "overall_score",
    "dimension_scores",
    "scoring_protocol",
    "session_record",
    "confidence",
    "needs_human_review",
    "scorer_version",
    "rubric_version",
    "task_family_version",
    "model_id",
    "llm_traces",
    "evaluator_conformance",
    "dimension_evidence",
    "trigger_codes",
    "trigger_evidence",
    "trigger_impacts",
)


def record_score_version(
    db: Session,
    *,
    tenant_id: str,
    session_id: str,
    record: StepsSessionRecord,
    rubric_record_id: str,
    rubric_owner_tenant_id: str | None,
    assessment_template_id: str | None,
    task_family_version: str,
    created_at: datetime | None = None,
    scored_at: datetime | None = None,
) -> str:
    """Insert one imported score version and return its run id; the caller commits.

    The run is completed and never current (mode "lab_import"). Its result is a steps_v1
    row that holds ``record``, its steps_scores and no model traces. The caller holds the
    session row lock.
    This writer never calls :func:`complete_score_run`, so the served run stays current.
    """
    now = datetime.now(timezone.utc)
    run_id = str(uuid4())
    mode: ScoreRunMode = "lab_import"
    dimension_scores, overall_score = steps_scores(record)
    db.add(
        ScoreRunModel(
            id=run_id,
            tenant_id=tenant_id,
            session_id=session_id,
            scorer_version=record.pins.engine_sha,
            rubric_record_id=rubric_record_id,
            rubric_version=record.version_label,
            rubric_owner_tenant_id=rubric_owner_tenant_id,
            assessment_template_id=assessment_template_id,
            status="completed",
            is_current=False,
            created_at=created_at if created_at is not None else now,
            model_id_served=record.pins.model_route,
            mode=mode,
        )
    )
    # The contract validator checks the steps_v1 record, scorer version, constants and scores.
    result = ScoreResult(
        session_id=UUID(session_id),
        score_run_id=UUID(run_id),
        scoring_protocol="steps_v1",
        session_record=record,
        objective_metrics={},
        dimension_scores=dimension_scores,
        overall_score=overall_score,
        confidence=STEPS_CONFIDENCE,
        needs_human_review=STEPS_NEEDS_HUMAN_REVIEW,
        scorer_version=record.pins.engine_sha,
        rubric_version=record.version_label,
        task_family_version=task_family_version,
        model_id=record.pins.model_route,
        llm_traces=[],
    )
    payload = result.model_dump(mode="json")
    db.flush()
    db.add(
        ScoreResultModel(
            id=str(result.id),
            tenant_id=tenant_id,
            session_id=session_id,
            score_run_id=run_id,
            scored_at=scored_at if scored_at is not None else now,
            **{column: payload[column] for column in _VERSION_RESULT_COLUMNS},
        )
    )
    db.flush()
    return run_id


def terminalize_orphan_score_runs(*, tenant_id: str, job_id: str, before_attempt: int | None = None) -> int:
    """Fail running runs from earlier attempts or rows with no attempt number.

    A worker can die after committing its ``running`` run and before completing
    it. The handler's exception path never runs, and reclaiming the lease runs
    the handler again under a new attempt.

    A worker can also stay alive after its lease expires. Limiting setup cleanup
    to earlier attempts and runs with no attempt number protects the invoking
    attempt's run and any later run. Orphans have ``is_current=False``, so failing
    them leaves the last successful current result in place.

    During setup, ``before_attempt`` is the invoking attempt. If retries are
    exhausted, omit it to fail every running run for the job.
    """
    statement = (
        update(ScoreRunModel)
        .where(ScoreRunModel.tenant_id == tenant_id)
        .where(ScoreRunModel.job_id == job_id)
        .where(ScoreRunModel.status == "running")
        .values(status="failed")
    )
    if before_attempt is not None:
        statement = statement.where(
            or_(ScoreRunModel.job_attempt < before_attempt, ScoreRunModel.job_attempt.is_(None))
        )
    with get_session_for_tenant(tenant_id) as db:
        result = cast(CursorResult, db.execute(statement))
        db.commit()
        return int(result.rowcount or 0)


def complete_score_run(
    *,
    tenant_id: str,
    session_id: str,
    run_id: str,
    status: str,
    scorer_version: str | None = None,
    model_id_served: str | None = None,
) -> dict[str, Any]:
    """Transition an in-flight (``running``) score run to a terminal status.

    On ``completed`` the run is atomically promoted: prior runs for the session
    flip to ``is_current=False`` and this run becomes ``is_current=True`` (the
    flip executes before the promotion so Postgres'
    ``uq_score_runs_current_per_session`` partial index is never violated). On
    ``failed`` the run keeps ``is_current=False`` — the last successful current
    result is not displaced.

    Only a ``running`` run moves. The row lock waits for a finalize that is promoting the
    run; a run that left ``running`` (a finalize committed although its caller saw an error,
    or a reclaim terminalized it) is returned unchanged.
    """
    with get_session_for_tenant(tenant_id) as db:
        row = db.execute(
            select(ScoreRunModel)
            .where(ScoreRunModel.tenant_id == tenant_id)
            .where(ScoreRunModel.session_id == session_id)
            .where(ScoreRunModel.id == run_id)
            .with_for_update()
        ).scalar_one()
        if row.status != "running":
            logger.warning("score_run_transition_refused run_id=%s status=%s target=%s", run_id, row.status, status)
            return _serialize_run(row)

        row.status = status
        if scorer_version is not None:
            row.scorer_version = scorer_version
        if model_id_served is not None:
            row.model_id_served = model_id_served

        if status == "completed":
            db.execute(
                update(ScoreRunModel)
                .where(ScoreRunModel.tenant_id == tenant_id)
                .where(ScoreRunModel.session_id == session_id)
                .where(ScoreRunModel.id != run_id)
                .values(is_current=False)
            )
            row.is_current = True

        db.commit()
        db.refresh(row)
        return _serialize_run(row)


def get_current_score_run(*, tenant_id: str, session_id: str) -> dict[str, Any] | None:
    """Return the ``is_current=True`` row for a session, if any."""
    with get_session_for_tenant(tenant_id) as db:
        row = db.execute(
            select(ScoreRunModel)
            .where(ScoreRunModel.tenant_id == tenant_id)
            .where(ScoreRunModel.session_id == session_id)
            .where(ScoreRunModel.is_current.is_(True))
        ).scalar_one_or_none()
        if row is None:
            return None
        return _serialize_run(row)
