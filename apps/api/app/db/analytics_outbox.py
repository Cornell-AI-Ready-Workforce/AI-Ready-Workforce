"""Phase 2B.4 — analytics outbox.

Single chokepoint for emitting pseudonymous aggregates into the
``analytics_*`` GLOBAL_SHARED tables. Public emitters accept fixed metric fields
rather than free-form payloads. ``cohort_id_for`` namespaces each operational
person identifier by tenant without copying either identifier into analytics.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select

from app.db.session import SessionLocal
from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsDeliveryEventModel,
    AnalyticsReviewOverrideModel,
    AnalyticsScoreCompletionModel,
    AnalyticsSessionSubmissionModel,
)


@dataclass(frozen=True)
class AnalyticsDeliveryEvent:
    id: str
    event_type: str
    source_table: str
    source_id: str
    payload: dict[str, Any]
    status: str
    attempts: int
    next_attempt_at: datetime | None
    lock_id: str | None
    locked_until: datetime | None
    last_error: str | None
    delivered_at: datetime | None
    created_at: datetime
    updated_at: datetime


def cohort_id_for(tenant_id: str, person_id: str) -> str:
    """Return the stable pseudonymous join key for a tenant-scoped person."""
    if not tenant_id or not person_id:
        raise ValueError("cohort_id_for requires non-empty tenant_id + person_id")
    digest = hashlib.sha256(
        f"{tenant_id}\x1f{person_id}".encode("utf-8")
    ).hexdigest()
    return digest


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _snapshot(row: AnalyticsDeliveryEventModel) -> AnalyticsDeliveryEvent:
    return AnalyticsDeliveryEvent(
        id=row.id,
        event_type=row.event_type,
        source_table=row.source_table,
        source_id=row.source_id,
        payload=dict(row.payload or {}),
        status=row.status,
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        lock_id=row.lock_id,
        locked_until=row.locked_until,
        last_error=row.last_error,
        delivered_at=row.delivered_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _add_delivery_event(
    db,
    *,
    event_type: str,
    source_table: str,
    source_id: str,
    payload: dict[str, Any],
    now: datetime,
) -> None:
    event_payload = {"event_type": event_type, **payload}
    db.add(
        AnalyticsDeliveryEventModel(
            id=str(uuid4()),
            event_type=event_type,
            source_table=source_table,
            source_id=source_id,
            payload=event_payload,
            status="pending",
            attempts=0,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        )
    )


# ---------------------------------------------------------------------------
# Public emit functions
# ---------------------------------------------------------------------------


def emit_score_completion(
    *,
    tenant_id: str,
    candidate_id: str,
    scorer_version: str,
    rubric_record_id: str,
    rubric_version: str,
    rubric_owner_kind: str,
    overall_score: float | None,
    needs_human_review: bool,
) -> None:
    cohort_id = cohort_id_for(tenant_id, candidate_id)
    now = _now()
    row = AnalyticsScoreCompletionModel(
        id=str(uuid4()),
        cohort_id=cohort_id,
        scorer_version=scorer_version,
        rubric_record_id=rubric_record_id,
        rubric_version=rubric_version,
        rubric_owner_kind=rubric_owner_kind,
        overall_score=overall_score,
        needs_human_review=needs_human_review,
        completed_at=now,
    )
    with SessionLocal() as db:
        db.add(row)
        _add_delivery_event(
            db,
            event_type="score_completion",
            source_table=row.__tablename__,
            source_id=row.id,
            now=now,
            payload={
                "cohort_id": cohort_id,
                "scorer_version": scorer_version,
                "rubric_record_id": rubric_record_id,
                "rubric_version": rubric_version,
                "rubric_owner_kind": rubric_owner_kind,
                "overall_score": overall_score,
                "needs_human_review": needs_human_review,
                "completed_at": _iso(now),
            },
        )
        db.commit()


def emit_session_submission(
    *,
    tenant_id: str,
    candidate_id: str,
    case_key: str,
    case_version: str,
    duration_seconds: int | None = None,
) -> None:
    cohort_id = cohort_id_for(tenant_id, candidate_id)
    now = _now()
    row = AnalyticsSessionSubmissionModel(
        id=str(uuid4()),
        cohort_id=cohort_id,
        case_key=case_key,
        case_version=case_version,
        duration_seconds=duration_seconds,
        submitted_at=now,
    )
    with SessionLocal() as db:
        db.add(row)
        _add_delivery_event(
            db,
            event_type="session_submission",
            source_table=row.__tablename__,
            source_id=row.id,
            now=now,
            payload={
                "cohort_id": cohort_id,
                "case_key": case_key,
                "case_version": case_version,
                "duration_seconds": duration_seconds,
                "submitted_at": _iso(now),
            },
        )
        db.commit()


def emit_review_override(
    *,
    tenant_id: str,
    candidate_id: str,
    override_direction: str,
    dimension_count: int,
) -> None:
    if override_direction not in {"up", "down", "flat"}:
        raise ValueError(
            f"override_direction must be 'up' | 'down' | 'flat', got {override_direction!r}"
        )
    cohort_id = cohort_id_for(tenant_id, candidate_id)
    now = _now()
    row = AnalyticsReviewOverrideModel(
        id=str(uuid4()),
        cohort_id=cohort_id,
        override_direction=override_direction,
        dimension_count=dimension_count,
        recorded_at=now,
    )
    with SessionLocal() as db:
        db.add(row)
        _add_delivery_event(
            db,
            event_type="review_override",
            source_table=row.__tablename__,
            source_id=row.id,
            now=now,
            payload={
                "cohort_id": cohort_id,
                "override_direction": override_direction,
                "dimension_count": dimension_count,
                "recorded_at": _iso(now),
            },
        )
        db.commit()


def emit_ai_call_summary(
    *,
    tenant_id: str,
    person_id: str,
    agent_type: str,
    resolved_model: str,
    latency_ms: int | None = None,
) -> None:
    cohort_id = cohort_id_for(tenant_id, person_id)
    now = _now()
    row = AnalyticsAICallSummaryModel(
        id=str(uuid4()),
        cohort_id=cohort_id,
        agent_type=agent_type,
        resolved_model=resolved_model,
        latency_ms=latency_ms,
        recorded_at=now,
    )
    with SessionLocal() as db:
        db.add(row)
        _add_delivery_event(
            db,
            event_type="ai_call_summary",
            source_table=row.__tablename__,
            source_id=row.id,
            now=now,
            payload={
                "cohort_id": cohort_id,
                "agent_type": agent_type,
                "resolved_model": resolved_model,
                "latency_ms": latency_ms,
                "recorded_at": _iso(now),
            },
        )
        db.commit()


def claim_due_delivery_events(
    *,
    now: datetime | None = None,
    limit: int = 100,
    lease_seconds: int = 60,
    lock_id: str | None = None,
) -> list[AnalyticsDeliveryEvent]:
    if limit <= 0:
        return []
    claimed_at = now or _now()
    normalized_lock_id = lock_id or str(uuid4())
    locked_until = claimed_at + timedelta(seconds=max(1, lease_seconds))

    with SessionLocal() as db:
        rows = (
            db.execute(
                select(AnalyticsDeliveryEventModel)
                .where(
                    or_(
                        AnalyticsDeliveryEventModel.status.in_(("pending", "retrying"))
                        & (
                            (AnalyticsDeliveryEventModel.next_attempt_at.is_(None))
                            | (AnalyticsDeliveryEventModel.next_attempt_at <= claimed_at)
                        ),
                        (AnalyticsDeliveryEventModel.status == "running")
                        & (AnalyticsDeliveryEventModel.locked_until <= claimed_at),
                    )
                )
                .order_by(
                    AnalyticsDeliveryEventModel.next_attempt_at.asc(),
                    AnalyticsDeliveryEventModel.created_at.asc(),
                )
                .limit(limit)
            )
            .scalars()
            .all()
        )
        snapshots: list[AnalyticsDeliveryEvent] = []
        for row in rows:
            row.status = "running"
            row.attempts += 1
            row.lock_id = normalized_lock_id
            row.locked_until = locked_until
            row.updated_at = claimed_at
            snapshots.append(_snapshot(row))
        db.commit()
        return snapshots


def mark_delivery_delivered(
    event_id: str,
    *,
    now: datetime | None = None,
) -> AnalyticsDeliveryEvent:
    delivered_at = now or _now()
    with SessionLocal() as db:
        row = db.get(AnalyticsDeliveryEventModel, event_id)
        if row is None:
            raise ValueError(f"analytics delivery event {event_id!r} not found")
        row.status = "delivered"
        row.delivered_at = delivered_at
        row.next_attempt_at = None
        row.lock_id = None
        row.locked_until = None
        row.last_error = None
        row.updated_at = delivered_at
        snapshot = _snapshot(row)
        db.commit()
        return snapshot


def mark_delivery_failed(
    event_id: str,
    *,
    error: str,
    now: datetime | None = None,
    retry_after_seconds: int = 60,
    max_attempts: int = 5,
) -> AnalyticsDeliveryEvent:
    failed_at = now or _now()
    with SessionLocal() as db:
        row = db.get(AnalyticsDeliveryEventModel, event_id)
        if row is None:
            raise ValueError(f"analytics delivery event {event_id!r} not found")
        row.last_error = error[:500]
        row.lock_id = None
        row.locked_until = None
        if row.attempts >= max(1, max_attempts):
            row.status = "failed"
            row.next_attempt_at = None
        else:
            row.status = "retrying"
            row.next_attempt_at = failed_at + timedelta(seconds=max(1, retry_after_seconds))
        row.updated_at = failed_at
        snapshot = _snapshot(row)
        db.commit()
        return snapshot
