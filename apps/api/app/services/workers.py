from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.jobs import WorkerHeartbeatModel
from app.schemas.jobs import WorkerHealthResponse, WorkerStatus
from app.services.jobs import get_stale_leases_for_tenant
from app.repositories.store import store


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _prune_ancient_worker_heartbeats(*, now: datetime, retention_seconds: float) -> None:
    if retention_seconds <= 0:
        return

    cutoff = now - timedelta(seconds=retention_seconds)
    with SessionLocal() as db:
        db.execute(delete(WorkerHeartbeatModel).where(WorkerHeartbeatModel.last_seen_at < cutoff))
        db.commit()


def touch_worker_heartbeat(worker_id: str, *, last_job_id: str | None = None) -> None:
    now = _now()
    payload = {
        "worker_id": worker_id,
        "last_seen_at": now.isoformat(),
        "last_job_id": last_job_id,
    }
    store.worker_heartbeats[worker_id] = payload


def get_worker_health(tenant_id: str) -> WorkerHealthResponse:
    now = _now()
    settings = get_settings()
    stale_after_seconds = int(settings.worker_stale_after_seconds)
    _prune_ancient_worker_heartbeats(
        now=now,
        retention_seconds=float(settings.worker_heartbeat_retention_seconds),
    )
    in_flight_grace_seconds = max(stale_after_seconds, stale_after_seconds * 10)
    worker_rows = sorted(store.worker_heartbeats.values(), key=lambda row: str(row.get("worker_id")))

    workers: list[WorkerStatus] = []
    for row in worker_rows:
        raw_last_seen = row.get("last_seen_at")
        if isinstance(raw_last_seen, str):
            last_seen_at = datetime.fromisoformat(raw_last_seen)
        elif isinstance(raw_last_seen, datetime):
            last_seen_at = raw_last_seen
        else:
            continue

        if last_seen_at.tzinfo is None:
            last_seen_at = last_seen_at.replace(tzinfo=timezone.utc)

        age_seconds = max(0, int((now - last_seen_at).total_seconds()))
        status = "ok" if age_seconds <= stale_after_seconds else "stale"
        workers.append(
            WorkerStatus(
                worker_id=str(row.get("worker_id")),
                last_seen_at=last_seen_at,
                seconds_since_last_seen=age_seconds,
                status=status,
                last_job_id=str(row.get("last_job_id")) if row.get("last_job_id") else None,
            )
        )

    recent_worker_ids = {
        item.worker_id for item in workers if item.seconds_since_last_seen <= in_flight_grace_seconds
    }
    stale_lease_rows = get_stale_leases_for_tenant(tenant_id, limit=500)
    stale_leases = len(
        [
            item
            for item in stale_lease_rows
            if item.lease_owner is None or item.lease_owner not in recent_worker_ids
        ]
    )
    has_recent_worker = bool(recent_worker_ids)
    overall_status = "ok" if stale_leases == 0 and has_recent_worker else "degraded"
    return WorkerHealthResponse(overall_status=overall_status, workers=workers, stale_leases=stale_leases, checked_at=now)
