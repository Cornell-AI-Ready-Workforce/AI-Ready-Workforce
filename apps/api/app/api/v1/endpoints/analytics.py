"""Platform aggregates plus tenant-scoped cohort reporting.

The Phase 2B.4 endpoints aggregate pseudonymous ``analytics_*`` GLOBAL_SHARED
tables for platform operators. The WS16 cohort endpoint reads tenant-owned
session/score data for hiring staff and exposes only reporting-floor-safe
groups.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, func, not_, select

from app.api.deps import require_platform_operator, require_roles
from app.core.principal_context import PlatformOperatorContext
from app.core.security import UserContext
from app.db.session import SessionLocal
from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsScoreCompletionModel,
)
from app.schemas.contracts import CohortReportResponse
from app.schemas.score_protocols import STEPS_VERSION_LABEL_PATTERN
from app.services import cohort_report
from app.services.steps_scoring import ENGINE_SHA


router = APIRouter(prefix="/v1/analytics", tags=["analytics"])

HiringUser = Annotated[
    UserContext,
    Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
]


@router.get("/cohort-report", response_model=CohortReportResponse)
def get_cohort_report(
    user: HiringUser,
    run_id: UUID | None = Query(default=None),
) -> CohortReportResponse:
    try:
        return cohort_report.build_cohort_report(
            user.tenant_id,
            str(run_id) if run_id is not None else None,
        ).response
    except cohort_report.CohortReportRunNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment run not found",
        ) from exc
    except cohort_report.CohortReportStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cohort report data is inconsistent. Retry scoring for affected "
                "sessions or contact support."
            ),
        ) from exc
    except cohort_report.CohortReportUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Cohort report data is temporarily unavailable. Retry the request "
                "or contact support."
            ),
        ) from exc


@router.get("/score-completions")
def list_score_completions(
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="analytics_score_completions_read")
    ),
) -> dict[str, Any]:
    # A completion row names no protocol; the steps_v1 key is an engine-sha scorer_version and a steps version
    # label: recovery_day_v1 or a scoring unit's label (L537). Every other row is a retired score and stays out of
    # the averages (L541).
    steps_key = and_(
        AnalyticsScoreCompletionModel.scorer_version.regexp_match(f"^{ENGINE_SHA.pattern}$"),
        AnalyticsScoreCompletionModel.rubric_version.regexp_match(STEPS_VERSION_LABEL_PATTERN),
    )
    window = [
        *([AnalyticsScoreCompletionModel.completed_at >= since] if since is not None else []),
        *([AnalyticsScoreCompletionModel.completed_at <= until] if until is not None else []),
    ]
    review_count_expr = func.sum(
        case(
            (AnalyticsScoreCompletionModel.needs_human_review.is_(True), 1),
            else_=0,
        )
    ).label("review_count")
    stmt = (
        select(
            AnalyticsScoreCompletionModel.rubric_record_id,
            AnalyticsScoreCompletionModel.rubric_version,
            func.count().label("count"),
            func.avg(AnalyticsScoreCompletionModel.overall_score).label("avg_score"),
            review_count_expr,
        )
        .where(steps_key, *window)
        .group_by(
            AnalyticsScoreCompletionModel.rubric_record_id,
            AnalyticsScoreCompletionModel.rubric_version,
        )
        .order_by(
            func.count().desc(),
            AnalyticsScoreCompletionModel.rubric_record_id.asc(),
            AnalyticsScoreCompletionModel.rubric_version.asc(),
        )
        .limit(limit)
    )
    excluded = select(func.count()).select_from(AnalyticsScoreCompletionModel).where(not_(steps_key), *window)

    items: list[dict[str, Any]] = []
    with SessionLocal() as db:
        excluded_count = db.execute(excluded).scalar_one()
        for row in db.execute(stmt).all():
            items.append(
                {
                    "rubric_record_id": row.rubric_record_id,
                    "rubric_version": row.rubric_version,
                    "count": int(row._mapping["count"]),
                    "avg_score": (
                        float(row.avg_score) if row.avg_score is not None else None
                    ),
                    "review_count": int(row.review_count or 0),
                }
            )
    return {"items": items, "retired_score_excluded_count": excluded_count}


@router.get("/ai-use-summary")
def ai_use_summary(
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    operator: PlatformOperatorContext = Depends(
        require_platform_operator(action="analytics_ai_use_summary_read")
    ),
) -> dict[str, Any]:
    stmt = (
        select(
            AnalyticsAICallSummaryModel.agent_type,
            AnalyticsAICallSummaryModel.resolved_model,
            func.count().label("count"),
            func.avg(AnalyticsAICallSummaryModel.latency_ms).label("avg_latency_ms"),
        )
        .group_by(
            AnalyticsAICallSummaryModel.agent_type,
            AnalyticsAICallSummaryModel.resolved_model,
        )
        .order_by(
            func.count().desc(),
            AnalyticsAICallSummaryModel.agent_type.asc(),
            AnalyticsAICallSummaryModel.resolved_model.asc(),
        )
        .limit(limit)
    )
    if since is not None:
        stmt = stmt.where(AnalyticsAICallSummaryModel.recorded_at >= since)
    if until is not None:
        stmt = stmt.where(AnalyticsAICallSummaryModel.recorded_at <= until)

    items: list[dict[str, Any]] = []
    with SessionLocal() as db:
        for row in db.execute(stmt).all():
            items.append(
                {
                    "agent_type": row.agent_type,
                    "resolved_model": row.resolved_model,
                    "count": int(row._mapping["count"]),
                    "avg_latency_ms": (
                        float(row.avg_latency_ms)
                        if row.avg_latency_ms is not None
                        else None
                    ),
                }
            )
    return {"items": items}
