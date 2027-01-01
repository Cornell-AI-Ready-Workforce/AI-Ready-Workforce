"""Score publication: whether a session's score is available, its feedback published, and its job running (B-R3).

Staff surfaces (participant list, cohort) answer from ``score_available``. Candidate surfaces (debrief,
self-reflection ``score_state``) answer from ``candidate_ready``. The two differ only while a report is
committed and its feedback is not yet served.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.models.events import EventLogModel
from app.repositories.store import store
from app.schemas.sessions import Session

Feedback = Literal["published", "unpublished", "not_required"]
JobExecution = Literal["idle", "active", "failed"]

_ACTIVE_JOB_STATUSES = frozenset({"pending", "running", "retrying"})


@dataclass(frozen=True)
class ScorePublication:
    score_available: bool
    feedback: Feedback
    job: JobExecution

    @property
    def candidate_ready(self) -> bool:
        """The candidate may read the score: it is available and its feedback is served or needs no serve."""
        return self.score_available and self.feedback != "unpublished"


def write_feedback_cards(*, feedback_condition: str, attempt_index: int | None) -> bool:
    """Only the Task 1 control skips card generation."""
    return not (feedback_condition == "self_reflection" and attempt_index == 1)


def feedback_required(*, feedback_condition: str, attempt_index: int | None, study_exit: bool = False) -> bool:
    """Candidate publication excludes the private study exit cards."""
    return not study_exit and write_feedback_cards(feedback_condition=feedback_condition, attempt_index=attempt_index)


def score_publication(
    *,
    score_available: bool,
    served: bool = False,
    required: bool = True,
    job_status: str | None = None,
) -> ScorePublication:
    """The one derivation of the three publication states.

    ``score_available`` is a report with a completed current run (the serving read), ``served`` a
    ``feedback_instance_served`` event, ``job_status`` the status of the session's latest score job.
    """
    feedback: Feedback = "published" if served else "unpublished" if required else "not_required"
    job: JobExecution = (
        "active" if job_status in _ACTIVE_JOB_STATUSES else "failed" if job_status == "failed_permanent" else "idle"
    )
    return ScorePublication(score_available=score_available, feedback=feedback, job=job)


def feedback_served(*, tenant_id: str, session_id: UUID) -> bool:
    """Whether the session has a served feedback instance, without reading its content."""
    with get_session_for_tenant(tenant_id) as db:
        return db.scalar(
            select(EventLogModel.id)
            .where(
                EventLogModel.tenant_id == tenant_id,
                EventLogModel.session_id == str(session_id),
                EventLogModel.event_type == "feedback_instance_served",
            )
            .limit(1)
        ) is not None


def session_score_publication(
    session: Session, *, score_available: bool, feedback_condition: str, attempt_index: int | None,
    job_status: str | None,
) -> ScorePublication:
    """The publication state of one session; reads the served event only when a served feedback can decide."""
    required = feedback_required(feedback_condition=feedback_condition, attempt_index=attempt_index,
                                 study_exit=session.policy.get("study_exit", False))
    served = score_available and required and feedback_served(tenant_id=session.tenant_id, session_id=session.id)
    return score_publication(score_available=score_available, served=served, required=required, job_status=job_status)


def _latest_score_job_for_session(*, session_id: UUID, tenant_id: str, preferred_job_id: str | None = None) -> dict[str, Any] | None:
    if preferred_job_id:
        try:
            preferred = store.job_runs.get(UUID(str(preferred_job_id)))
        except ValueError:
            preferred = None
        if preferred is not None and preferred.get("tenant_id") == tenant_id:
            return preferred

    candidates = store.job_runs.values_where(
        tenant_id=tenant_id, job_type="score", target_type="session", target_id=str(session_id),
    )
    return max(candidates, key=lambda item: str(item.get("created_at") or "")) if candidates else None


def job_error_fields(job_payload: dict[str, Any] | None) -> tuple[str | None, str | None]:
    """The error code and the fixed failure detail of a failed or retrying score job; the detail hides internals."""
    if job_payload is None:
        return None, None
    if job_payload.get("status") not in {"failed_permanent", "retrying"}:
        return None, None
    error_code = job_payload.get("error_code")
    request_payload = job_payload.get("request_payload")
    request_id = (
        request_payload.get("request_id")
        if isinstance(request_payload, dict)
        else None
    )
    if not isinstance(request_id, str) or not request_id:
        request_id = f"job-{job_payload.get('id', 'unknown')}"
    return (
        str(error_code) if error_code else None,
        f"Scoring failed. Contact support with request ID: {request_id}.",
    )
