"""Per-tenant worker dispatch (Phase 2A.1b).

Workers cannot lease ``job_runs`` rows under RLS without a tenant context
already set. This module reads the GLOBAL_SHARED ``job_dispatch_summary``
table (maintained by a trigger on ``job_runs``) to discover which tenants
have due work, then yields tenant principals so the existing lease loop
can run with the right RLS context.

The summary table holds only tenant_id and counts — no payload or
operational data — so reading it without an RLS context is safe.
"""

from __future__ import annotations

from concurrent.futures import Future
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from time import monotonic

from sqlalchemy import and_, or_, select

from app.core.principal_context import PrincipalContext
from app.core.principal_context import with_principal
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.jobs import JobDispatchSummaryModel, JobRunModel
from app.repositories.store import store


class TenantDiscovery:
    """Share each discovery query and its result across a worker's slots."""

    def __init__(self, poll_interval_seconds: float) -> None:
        self._interval = poll_interval_seconds
        self._lock = Lock()
        self._pending: Future[tuple[str, ...]] | None = None
        self._next_poll_at = 0.0

    def read(self) -> tuple[tuple[str, ...], float]:
        with self._lock:
            pending = self._pending
            now = monotonic()
            refresh = pending is None or (pending.done() and now >= self._next_poll_at)
            if refresh:
                self._pending = pending = Future()
                self._next_poll_at = now + self._interval
            next_poll_at = self._next_poll_at

        assert pending is not None
        if refresh:
            try:
                tenants = tuple(list_tenants_with_pending_jobs())
            except BaseException as exc:
                # Wake peers with the error so their normal dispatch retry policy still runs.
                pending.set_exception(exc)
            else:
                pending.set_result(tenants)
        return pending.result(), next_poll_at


@dataclass
class SlotDispatch:
    discovery: TenantDiscovery
    interactive_only: bool
    next_poll_at: float | None = None

    def list_tenants(self) -> tuple[str, ...]:
        tenants, self.next_poll_at = self.discovery.read()
        return tenants


current_slot_dispatch: ContextVar[SlotDispatch | None] = ContextVar("current_slot_dispatch", default=None)


def list_tenants_with_pending_jobs(*, limit: int | None = 32) -> list[str]:
    """Return tenant_ids with pending work or expired running leases.

    Reads from ``job_dispatch_summary`` (GLOBAL_SHARED, no RLS). Ordered
    by ``last_pending_at`` / ``earliest_lease_expires_at`` ascending so
    older work and stale leases are preferred — basic fairness across
    tenants.
    """
    tenant_ids: list[str] = []
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        rows = (
            db.execute(
                select(JobDispatchSummaryModel.tenant_id)
                .where(
                    or_(
                        JobDispatchSummaryModel.pending_count > 0,
                        and_(
                            JobDispatchSummaryModel.running_count > 0,
                            # A NULL extremum with running jobs is the trigger's race (A-J3): it computes
                            # extrema before the summary lock, so treat the tenant as due.
                            # TODO(W2a A-J3): the dispatch summary trigger must compute extrema under the summary lock
                            or_(
                                JobDispatchSummaryModel.earliest_lease_expires_at.is_(None),
                                JobDispatchSummaryModel.earliest_lease_expires_at <= now,
                            ),
                        ),
                    )
                )
                .order_by(
                    JobDispatchSummaryModel.last_pending_at.asc(),
                    JobDispatchSummaryModel.earliest_lease_expires_at.asc(),
                )
                .limit(limit)
            )
            .scalars()
            .all()
        )
        tenant_ids.extend(str(row) for row in rows)

    seen = set(tenant_ids)
    for row in store.tenant_databases.values():
        tenant_id = str(row.get("tenant_id") if isinstance(row, dict) else row.tenant_id)
        if not tenant_id or tenant_id in seen:
            continue
        with with_principal(worker_principal_for_tenant(tenant_id)):
            with get_session_for_tenant(tenant_id) as db:
                has_due_job = (
                    db.execute(
                        select(JobRunModel.id)
                        .where(
                            or_(
                                and_(
                                    JobRunModel.status == "pending",
                                ),
                                and_(
                                    JobRunModel.status == "retrying",
                                    JobRunModel.next_attempt_at.is_not(None),
                                    JobRunModel.next_attempt_at <= now,
                                ),
                                and_(
                                    JobRunModel.status == "running",
                                    JobRunModel.lease_expires_at.is_not(None),
                                    JobRunModel.lease_expires_at <= now,
                                ),
                            )
                        )
                        .limit(1)
                    ).first()
                    is not None
                )
        if has_due_job:
            tenant_ids.append(tenant_id)
            seen.add(tenant_id)
        if limit is not None and len(tenant_ids) >= limit:
            break
    return tenant_ids[:limit]


def worker_principal_for_tenant(tenant_id: str) -> PrincipalContext:
    """Build the PrincipalContext a worker uses when leasing for a tenant."""
    return PrincipalContext(
        tenant_id=tenant_id,
        user_id="worker",
        actor_type="worker",
        roles=("worker",),
    )
