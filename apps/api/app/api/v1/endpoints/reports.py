from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.contracts import (
    HumanReviewRecord,
    HumanReviewUpdateRequest,
    InterpretationRequest,
    InterpretationView,
    PublicReport,
    ReportSummary,
    ReportSummaryDimension,
    ScoreResult,
    ScoringVersionLock,
)
from app.schemas.jobs import (
    JobAccepted,
)
from app.repositories.audit import audit
from app.services.analytics_events import emit_human_review_override
from app.services.fluency_framework import FLUENCY_DEFINITIONS
from app.services.interpretation_views import get_interpretation_view
from app.services.retired_score_guard import refuse_retired_score
from app.services.instrument_snapshot import rubric_from_snapshot
from app.services.jobs import submit_job
from app.services.llm_call_records import llm_usage_diagnostics_for_session
from app.services.memory import sync_human_review_memory
from app.services.report_diagnostics import report_diagnostics_from_events
from app.repositories.runtime import scoring_repository, session_repository
from app.services.public_scores import public_report, public_score_trigger_codes
from app.repositories.store import store

router = APIRouter(prefix="/v1/reports", tags=["reports"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get_human_review_record(session_id: UUID) -> HumanReviewRecord | None:
    payload = store.human_reviews.get(session_id)
    if payload is None:
        return None
    return HumanReviewRecord.model_validate(payload)


def _has_review_overrides(
    *,
    override_overall_score: float | None,
    dimension_overrides: dict[str, float],
) -> bool:
    return override_overall_score is not None or bool(dimension_overrides)


def _summary_human_review_status(
    human_review: HumanReviewRecord | None,
    *,
    needs_human_review: bool | None,
) -> str | None:
    if human_review is not None:
        return human_review.review_status
    if needs_human_review is None:
        return None
    return "required" if needs_human_review else "clear"


def _resolve_review_status(
    payload: HumanReviewUpdateRequest,
    existing: HumanReviewRecord | None,
    *,
    has_overrides: bool,
) -> str:
    if has_overrides:
        if payload.review_status is not None and payload.review_status != "overridden":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Reviewer overrides require review_status=overridden",
            )
        return "overridden"
    if payload.review_status is not None:
        return payload.review_status
    if existing is not None:
        return existing.review_status
    return "pending"


def _enforce_human_review_rationale(*, review_status: str, notes_markdown: str | None) -> None:
    if review_status == "pending":
        return
    if notes_markdown is not None and notes_markdown.strip():
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Human review rationale is required for approved, challenged, or overridden reviews",
    )


def _summary_dimensions(score: ScoreResult) -> list[ReportSummaryDimension]:
    return [
        ReportSummaryDimension(
            key=str(key),
            score=value,
            definition=FLUENCY_DEFINITIONS.get(str(key)),
        )
        for key, value in score.dimension_scores.items()
    ]


@router.get("/{session_id}", response_model=PublicReport)
def get_report(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> PublicReport:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="Report not found")
    # After the tenant check: a stored retired row answers 409 scoring_protocol_retired (L539).
    existing = scoring_repository.get_report(session_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Report not found")
    audit(user, "read", "report", str(session_id))
    return public_report(existing)


@router.get("/{session_id}/summary", response_model=ReportSummary)
def get_report_summary(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> ReportSummary:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    human_review = _get_human_review_record(session_id)
    has_human_review = human_review is not None

    report = scoring_repository.get_report(session_id)
    if report is None:
        audit(user, "read", "report_summary", str(session_id), {"report_available": False})
        summary = ReportSummary(
            session_id=session_id,
            session_status=session.status,
            report_available=False,
            needs_human_review=None,
            trigger_codes=[],
            trigger_count=0,
            last_scored_at=None,
            scoring_version_lock=None,
            has_human_review=has_human_review,
            human_review_status=_summary_human_review_status(human_review, needs_human_review=None),
            final_score_source=None,
        )
        return summary

    score = report.score_result
    public_triggers = public_score_trigger_codes(score.trigger_codes)
    override_applied = has_human_review and human_review.override_overall_score is not None
    summary = ReportSummary(
        session_id=session_id,
        session_status=session.status,
        report_available=True,
        overall_score=score.overall_score,
        dimensions=_summary_dimensions(score),
        needs_human_review=score.needs_human_review,
        trigger_codes=public_triggers,
        trigger_count=len(public_triggers),
        last_scored_at=score.scored_at,
        scoring_version_lock=ScoringVersionLock(
            scorer_version=score.scorer_version,
            rubric_version=score.rubric_version,
            task_family_version=score.task_family_version,
            model_id=score.model_id,
        ),
        has_human_review=has_human_review,
        human_review_status=_summary_human_review_status(human_review, needs_human_review=score.needs_human_review),
        final_score_source="human_override" if override_applied else "model",
        score_diagnostics=report_diagnostics_from_events(
            session_repository.list_events(session_id),
            score_result_id=score.id,
        ),
        llm_usage=llm_usage_diagnostics_for_session(
            tenant_id=user.tenant_id,
            session_id=str(session_id),
        ),
    )
    audit(user, "read", "report_summary", str(session_id), {"report_available": True})
    return summary


@router.get("/{session_id}/human-review", response_model=HumanReviewRecord)
def get_human_review(
    session_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> HumanReviewRecord:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    existing = _get_human_review_record(session_id)
    if existing is not None:
        audit(user, "read", "human_review", str(session_id), {"exists": True})
        return existing

    now = _now()
    payload = HumanReviewRecord(
        session_id=session_id,
        tenant_id=user.tenant_id,
        review_status="pending",
        notes_markdown=None,
        tags=[],
        override_overall_score=None,
        dimension_overrides={},
        reviewer_id=None,
        tool_version_at_decision=session.tool_version_at_decision,
        notice_delivered_at=session.notice_delivered_at,
        created_at=now,
        updated_at=now,
    )
    audit(user, "read", "human_review", str(session_id), {"exists": False})
    return payload


@router.put("/{session_id}/human-review", response_model=HumanReviewRecord)
def put_human_review(
    session_id: UUID,
    payload: HumanReviewUpdateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> HumanReviewRecord:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    # L539: no review is written over a retired score.
    refuse_retired_score(session_id, tenant_id=user.tenant_id)

    now = _now()
    existing = _get_human_review_record(session_id)
    created_at = existing.created_at if existing is not None else now

    dimension_overrides = (
        {key: float(value) for key, value in payload.dimension_overrides.items()}
        if isinstance(payload.dimension_overrides, dict)
        else (existing.dimension_overrides if existing is not None else {})
    )
    if dimension_overrides:
        score = scoring_repository.get_score(session_id)
        scored_keys = set(score.dimension_scores) if score is not None else set()
        frozen_keys = {dimension.key for dimension in rubric_from_snapshot(session.instrument_snapshot).dimensions}
        unknown_keys = set(dimension_overrides) - (scored_keys & frozen_keys)
        if unknown_keys:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown rubric dimension overrides: {', '.join(sorted(unknown_keys))}",
            )
    notes_markdown = (
        payload.notes_markdown
        if payload.notes_markdown is not None
        else (existing.notes_markdown if existing is not None else None)
    )
    override_overall_score = (
        payload.override_overall_score
        if payload.override_overall_score is not None
        else (existing.override_overall_score if existing is not None else None)
    )
    has_overrides = _has_review_overrides(
        override_overall_score=override_overall_score,
        dimension_overrides=dimension_overrides,
    )
    review_status = _resolve_review_status(payload, existing, has_overrides=has_overrides)
    _enforce_human_review_rationale(review_status=review_status, notes_markdown=notes_markdown)
    row = HumanReviewRecord(
        session_id=session_id,
        tenant_id=user.tenant_id,
        review_status=review_status,
        notes_markdown=notes_markdown,
        tags=payload.tags if payload.tags is not None else (existing.tags if existing is not None else []),
        override_overall_score=override_overall_score,
        dimension_overrides=dimension_overrides,
        reviewer_id=user.user_id,
        tool_version_at_decision=session.tool_version_at_decision,
        notice_delivered_at=session.notice_delivered_at,
        created_at=created_at,
        updated_at=now,
    )
    store.human_reviews[session_id] = row.model_dump(mode="json")
    sync_human_review_memory(row)
    emit_human_review_override(
        session=session,
        override_overall_score=row.override_overall_score,
        dimension_overrides=row.dimension_overrides,
    )
    rationale_text = row.notes_markdown.strip() if row.notes_markdown else ""
    audit(
        user,
        "update",
        "human_review",
        str(session_id),
        {
            "review_status": row.review_status,
            "override_overall_score": row.override_overall_score,
            "dimension_override_count": len(row.dimension_overrides),
            "rationale_present": bool(rationale_text),
            "rationale_length": len(rationale_text),
            "tags_count": len(row.tags),
            "human_review_source": "report_human_review",
        },
    )
    return row


@router.post("/{session_id}/interpret", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
def create_interpretation(
    session_id: UUID,
    payload: InterpretationRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JobAccepted:
    if idempotency_key is None or not idempotency_key.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Idempotency-Key header")

    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    if scoring_repository.get_score(session_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")

    accepted = submit_job(
        job_type="interpretation_generate",
        target_type="session",
        target_id=session_id,
        user=user,
        request_payload={"session_id": str(session_id), "interpretation_request": payload.model_dump(mode="json")},
        idempotency_key=idempotency_key,
    )
    audit(user, "submit_job", "report_interpret", str(session_id), {"job_id": str(accepted.job_id)})
    return accepted


@router.get("/{session_id}/interpretations/{view_id}", response_model=InterpretationView)
def get_interpretation(
    session_id: UUID,
    view_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> InterpretationView:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interpretation view not found")
    view = get_interpretation_view(session_id, view_id)
    if view is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interpretation view not found")
    return view
