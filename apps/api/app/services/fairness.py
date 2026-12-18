from __future__ import annotations

import math
from datetime import datetime, timezone
from statistics import fmean
from uuid import UUID

from sqlalchemy import and_, select

from app.db.router import get_session_for_tenant
from app.models.entities import FairnessSmokeRunModel, ReportModel, ScoreResultModel
from app.models.sessions import SessionModel
from app.schemas.fairness import FairnessSmokeRun, FairnessSmokeRunCreate
from app.schemas.score_protocols import (
    SCORING_PROTOCOL_RETIRED, STEPS_DIMENSIONS, ScoringProtocolRetiredError, is_retired_score,
)
from app.repositories.store import store
from app.services.retired_copies import copy_protocols, fairness_copy


MIN_FAIRNESS_SMOKE_SAMPLE_SIZE = 8
# Canonical smoke-artifact claim text; the artifact check pins this exact value.
FAIRNESS_SMOKE_CLAIM_BOUNDARY = "Operational smoke check of the fairness pipeline."


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 3) if denominator else 0.0


def _subset_record(record: object) -> bool:
    """A steps_v1 record of a unit that names fewer than the 4 dimensions (L760); it has no overall score."""
    dimensions = record.get("dimensions") if isinstance(record, dict) else None
    return isinstance(dimensions, dict) and bool(dimensions) and set(dimensions) < STEPS_DIMENSIONS


def _score_observations(
    tenant_id: str,
    *,
    target_session_id: UUID | None = None,
) -> tuple[list[dict[str, float | bool | str]], int, int]:
    """The served live scores in scope, and the counts of sessions left out: a retired served score (L541),
    and a served score of a subset unit, which has no overall score (L760)."""
    observations: list[dict[str, float | bool | str]] = []
    invalid_session_ids: list[str] = []
    retired_count = subset_count = 0
    query = select(
        SessionModel.id, ScoreResultModel.scoring_protocol, ScoreResultModel.overall_score,
        ScoreResultModel.needs_human_review, ScoreResultModel.session_record,
    ).join(ReportModel, and_(
        ReportModel.tenant_id == tenant_id, ReportModel.session_id == SessionModel.id,
    )).outerjoin(ScoreResultModel, and_(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.id == ReportModel.score_result_id,
    )).where(SessionModel.tenant_id == tenant_id, SessionModel.is_preview.is_(False)).order_by(
        SessionModel.updated_at.desc())
    if target_session_id is not None:
        query = query.where(SessionModel.id == str(target_session_id))
    with get_session_for_tenant(tenant_id) as db:
        rows = db.execute(query).all()
    for session_id, protocol, overall_score, needs_human_review, record in rows:
        if is_retired_score(protocol):
            retired_count += 1
            continue
        if _subset_record(record):
            # A subset row has no overall score by design; an overall score on one is bad data.
            if overall_score is None:
                subset_count += 1
            else:
                invalid_session_ids.append(str(session_id))
            continue
        if (
            isinstance(overall_score, bool)
            or not isinstance(overall_score, (int, float))
            or not math.isfinite(overall_score)
            or not 0 <= overall_score <= 1
            or not isinstance(needs_human_review, bool)
        ):
            invalid_session_ids.append(str(session_id))
            continue
        observations.append(
            {
                "session_id": str(session_id),
                "overall_score": float(overall_score),
                "needs_human_review": needs_human_review,
            }
        )
    if invalid_session_ids:
        raise ValueError(
            f"fairness_score_data_invalid:{','.join(sorted(invalid_session_ids))}"
        )
    return observations, retired_count, subset_count


def _overall_group_metrics(observations: list[dict[str, float | bool | str]]) -> dict[str, float | int]:
    sample_size = len(observations)
    scores = [float(item["overall_score"]) for item in observations]
    return {
        "sample_size": sample_size,
        "mean_score": round(fmean(scores), 3) if scores else 0.0,
        "needs_human_review_rate": _rate(
            sum(1 for item in observations if bool(item["needs_human_review"])),
            sample_size,
        ),
    }


def _alerts(
    observations: list[dict[str, float | bool | str]],
    *,
    include_language_proxy: bool,
) -> list[dict[str, str | int]]:
    sample_size = len(observations)
    alerts: list[dict[str, str | int]] = []
    if sample_size == 0:
        alerts.append(
            {
                "code": "no_score_data",
                "severity": "warning",
                "message": "No completed score reports matched the fairness smoke scope.",
            }
        )
    elif sample_size < MIN_FAIRNESS_SMOKE_SAMPLE_SIZE:
        alerts.append(
            {
                "code": "sample_size_below_smoke_minimum",
                "severity": "warning",
                "minimum_sample_size": MIN_FAIRNESS_SMOKE_SAMPLE_SIZE,
                "message": "Sample is too small for even a lightweight subgroup smoke signal.",
            }
        )
    if include_language_proxy:
        alerts.append(
            {
                "code": "group_data_unavailable",
                "severity": "info",
                "message": "No protected-class or validated proxy groups are collected in this smoke run.",
            }
        )
    return alerts


def create_fairness_smoke_run(
    tenant_id: str,
    payload: FairnessSmokeRunCreate,
    *,
    created_by: str | None = None,
    submitted_job_id: UUID | None = None,
    request_id: str | None = None,
) -> FairnessSmokeRun:
    observations, retired_count, subset_count = _score_observations(
        tenant_id, target_session_id=payload.target_session_id,
    )
    sample_size = len(observations)

    summary = {
        "sample_size": sample_size,
        "retired_score_excluded_count": retired_count,
        "subset_score_excluded_count": subset_count,
        "scope_applied": {
            "scope": payload.scope,
            "target_session_id": str(payload.target_session_id) if payload.target_session_id is not None else None,
        },
        "claim_boundary": FAIRNESS_SMOKE_CLAIM_BOUNDARY,
        "fairness_claim_allowed": False,
        "cohort_readiness": {
            "minimum_sample_size": MIN_FAIRNESS_SMOKE_SAMPLE_SIZE,
            "meets_minimum": sample_size >= MIN_FAIRNESS_SMOKE_SAMPLE_SIZE,
            "four_fifths_rule_status": "not_run_no_group_data",
        },
        "group_metrics": {
            "overall": _overall_group_metrics(observations),
            "language_proxy": {
                "enabled": payload.include_language_proxy,
                "sample_size": 0,
                "delta_vs_overall": None,
                "status": "not_run_no_group_data" if payload.include_language_proxy else "disabled",
            },
        },
        "alerts": _alerts(observations, include_language_proxy=payload.include_language_proxy),
    }

    run = FairnessSmokeRun(
        tenant_id=tenant_id,
        scope=payload.scope,
        status="completed",
        created_by=created_by,
        submitted_job_id=submitted_job_id,
        request_id=request_id,
        target_session_id=payload.target_session_id,
        evidence_refs={
            "scope": payload.scope,
            "target_session_id": str(payload.target_session_id) if payload.target_session_id is not None else None,
            "sample_size": sample_size,
            "analyzed_session_ids": [str(item["session_id"]) for item in observations],
        },
        summary=summary,
        created_at=datetime.now(timezone.utc),
    )
    store.fairness_smoke_runs[run.id] = run.model_dump(mode="json")
    return run


def get_fairness_smoke_run(run_id: UUID) -> FairnessSmokeRun | None:
    payload = store.fairness_smoke_runs.get(run_id)
    if payload is None:
        return None
    return FairnessSmokeRun.model_validate(payload)


def list_fairness_smoke_runs_for_tenant(
    tenant_id: str,
    *,
    scope: str | None = None,
    status: str | None = None,
    target_session_id: UUID | None = None,
    limit: int = 20,
) -> list[FairnessSmokeRun]:
    target_session_id_str = str(target_session_id) if target_session_id is not None else None
    bounded_limit = min(max(limit, 1), 100)
    query = select(FairnessSmokeRunModel).where(FairnessSmokeRunModel.tenant_id == tenant_id)
    for column, value in ((FairnessSmokeRunModel.scope, scope), (FairnessSmokeRunModel.status, status),
                          (FairnessSmokeRunModel.target_session_id, target_session_id_str)):
        if value is not None:
            query = query.where(column == value)
    with get_session_for_tenant(tenant_id) as db:
        payloads = [store.fairness_smoke_runs._serialize_row(row) for row in db.scalars(
            query.order_by(FairnessSmokeRunModel.created_at.desc()).limit(bounded_limit),
        )]
    items: list[FairnessSmokeRun] = []
    for payload in payloads:
        run = FairnessSmokeRun.model_validate(payload)
        if run.tenant_id != tenant_id:
            continue
        if scope is not None and run.scope != scope:
            continue
        if status is not None and run.status != status:
            continue
        if target_session_id_str is not None and str(run.target_session_id) != target_session_id_str:
            continue
        items.append(run)
    items.sort(key=lambda item: item.created_at, reverse=True)
    items = items[:bounded_limit]
    # L539: a run over a retired score lists with a null summary.
    protocols = copy_protocols(tenant_id, [fairness_copy(item.evidence_refs, item.created_at) for item in items])
    return [
        item.model_copy(update={"summary": None, "score_status": SCORING_PROTOCOL_RETIRED}) if protocol else item
        for item, protocol in zip(items, protocols, strict=True)
    ]


def refuse_retired_fairness_run(run: FairnessSmokeRun) -> None:
    """Raise ScoringProtocolRetiredError for a run over a retired score (L539)."""
    protocol = copy_protocols(run.tenant_id, [fairness_copy(run.evidence_refs, run.created_at)])[0]
    if protocol is not None:
        raise ScoringProtocolRetiredError(protocol)
