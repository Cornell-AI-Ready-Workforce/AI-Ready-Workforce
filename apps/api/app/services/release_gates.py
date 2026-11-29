from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select

from app.db.router import get_session_for_tenant
from app.models.jobs import ReleaseGateSnapshotModel
from app.schemas.operator import ReleaseGateSnapshot, ReleaseGateSnapshotUpsertRequest


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _gate_age_hours(generated_at: datetime | None, *, now: datetime) -> float | None:
    if generated_at is None:
        return None
    return max(0.0, (_as_utc(now) - _as_utc(generated_at)).total_seconds() / 3600)


def _freshness_status(row: ReleaseGateSnapshotModel, *, now: datetime) -> tuple[str, str, float | None]:
    age_hours = _gate_age_hours(row.generated_at, now=now)
    status = row.status
    detail = row.detail
    if row.status == "passed":
        max_age_hours = float(row.max_age_hours or 48.0)
        if age_hours is None:
            status = "stale"
            detail = "Release gate snapshot is marked passed but has no generated_at timestamp."
        elif age_hours > max_age_hours:
            status = "stale"
            detail = f"Release gate snapshot is {age_hours:.1f} hours old, older than {max_age_hours:g} hours."
    return status, detail, age_hours


def _row_to_snapshot(row: ReleaseGateSnapshotModel) -> ReleaseGateSnapshot:
    status, detail, age_hours = _freshness_status(row, now=_now())
    return ReleaseGateSnapshot(
        id=UUID(row.id),
        tenant_id=row.tenant_id,
        gate_id=row.gate_id,
        status=status,
        detail=detail,
        generated_at=row.generated_at,
        age_hours=age_hours,
        manifest_path=row.manifest_path,
        manifest_schema=row.manifest_schema,
        max_age_hours=row.max_age_hours,
        git_sha=row.git_sha,
        run_id=row.run_id,
        task_family_id=row.task_family_id,
        session_count=row.session_count,
        source=row.source,
        metadata=dict(row.metadata_json or {}),
        updated_by_user_id=row.updated_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def get_release_gate_snapshot(*, tenant_id: str, gate_id: str) -> ReleaseGateSnapshot | None:
    with get_session_for_tenant(tenant_id) as db:
        row = db.execute(
            select(ReleaseGateSnapshotModel).where(
                ReleaseGateSnapshotModel.tenant_id == tenant_id,
                ReleaseGateSnapshotModel.gate_id == gate_id,
            )
        ).scalar_one_or_none()
        return _row_to_snapshot(row) if row is not None else None


def upsert_release_gate_snapshot(
    *,
    tenant_id: str,
    gate_id: str,
    payload: ReleaseGateSnapshotUpsertRequest,
    updated_by_user_id: str,
) -> ReleaseGateSnapshot:
    now = _now()
    with get_session_for_tenant(tenant_id) as db:
        row = db.execute(
            select(ReleaseGateSnapshotModel).where(
                ReleaseGateSnapshotModel.tenant_id == tenant_id,
                ReleaseGateSnapshotModel.gate_id == gate_id,
            )
        ).scalar_one_or_none()
        if row is None:
            row = ReleaseGateSnapshotModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                gate_id=gate_id,
                created_at=now,
            )
            db.add(row)

        row.status = payload.status
        row.detail = payload.detail
        row.generated_at = payload.generated_at
        row.manifest_path = payload.manifest_path
        row.manifest_schema = payload.manifest_schema
        row.max_age_hours = payload.max_age_hours
        row.git_sha = payload.git_sha
        row.run_id = payload.run_id
        row.task_family_id = payload.task_family_id
        row.session_count = payload.session_count
        row.source = payload.source
        row.metadata_json = dict(payload.metadata)
        row.updated_by_user_id = updated_by_user_id
        row.updated_at = now
        db.commit()
        db.refresh(row)
        return _row_to_snapshot(row)
