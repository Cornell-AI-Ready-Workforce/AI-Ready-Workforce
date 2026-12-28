"""Publish job-queue SLO counts as CloudWatch metrics (audit #25).

The effective dead-letter is a job's ``failed_permanent`` status, and stale
leases mark work whose owner vanished. Both were surfaced only by the on-demand
``/v1/slo`` endpoint — nothing alarmed on them, so a buyer's permanently-failed
scoring/export jobs accumulated with zero proactive notification.

The worker calls :func:`emit_job_queue_slo_metrics` on a coarse cadence to push
``FailedPermanentUnrecoveredRecent``, ``StaleLeases``, and ``OldestPendingAge``
into CloudWatch (namespace ``AIW/JobQueue``, dimensioned by tenant). An additional
undimensioned age metric takes the maximum across all dispatch tenants. Age
starts at next_attempt_at, or created_at when no attempt time is scheduled.
The default cadence is 60 seconds. Emission is gated by
``cloudwatch_metrics_enabled`` so dev and the test suite never reach AWS.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.services.jobs import get_queue_runtime_metrics
from app.services.workers import get_worker_health

FAILED_PERMANENT_METRIC = "FailedPermanentUnrecoveredRecent"
STALE_LEASES_METRIC = "StaleLeases"
OLDEST_PENDING_AGE_METRIC = "OldestPendingAge"


def collect_job_queue_slo_metrics(tenant_id: str) -> dict[str, int]:
    """Queue failure counts and oldest pending/retrying age for ``tenant_id``."""
    queue = get_queue_runtime_metrics(tenant_id)
    health = get_worker_health(tenant_id)
    return {
        FAILED_PERMANENT_METRIC: int(queue["queue_failed_permanent_unrecovered_recent_count"]),
        STALE_LEASES_METRIC: int(health.stale_leases),
        OLDEST_PENDING_AGE_METRIC: int(queue["queue_oldest_pending_age_seconds"]),
    }


def _cloudwatch_client() -> Any:
    import boto3  # imported lazily so dev/test never need the client
    from botocore.config import Config

    # The worker main loop waits for this call, and it also starts the timebox sweep.
    # One retry keeps the datapoint, because the queue age alarm treats missing data as breaching.
    client_config = Config(connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 2})
    return boto3.client("cloudwatch", config=client_config)


def emit_job_queue_slo_metrics(
    tenant_id: str | None, *, client: Any | None = None, settings: Any | None = None
) -> dict[str, int] | None:
    """Push the SLO counts to CloudWatch. No-op (returns ``None``) when disabled."""
    settings = settings or get_settings()
    if not settings.cloudwatch_metrics_enabled:
        return None
    from app.core.principal_context import with_principal
    from app.services.job_dispatch import list_tenants_with_pending_jobs, worker_principal_for_tenant

    tenants = set(list_tenants_with_pending_jobs(limit=None))
    if tenant_id:
        # Keep the dedicated tenant's failure/lease series alive when its queue is empty.
        tenants.add(tenant_id)
    metrics = {FAILED_PERMANENT_METRIC: 0, STALE_LEASES_METRIC: 0, OLDEST_PENDING_AGE_METRIC: 0}
    metric_data = []
    for tenant in sorted(tenants):
        with with_principal(worker_principal_for_tenant(tenant)):
            tenant_metrics = collect_job_queue_slo_metrics(tenant)
        for name, value in tenant_metrics.items():
            metrics[name] = max(metrics[name], value) if name == OLDEST_PENDING_AGE_METRIC else metrics[name] + value
            metric_data.append({
                "MetricName": name,
                "Dimensions": [{"Name": "TenantId", "Value": tenant}],
                "Value": float(value),
                "Unit": "Seconds" if name == OLDEST_PENDING_AGE_METRIC else "Count",
            })
    # Publish only after every tenant read succeeds. Failure leaves a missing
    # datapoint for the alarm; an idle worker explicitly publishes zero.
    metric_data.append({
        "MetricName": OLDEST_PENDING_AGE_METRIC,
        "Value": float(metrics[OLDEST_PENDING_AGE_METRIC]),
        "Unit": "Seconds",
    })
    cloudwatch = client or _cloudwatch_client()
    cloudwatch.put_metric_data(
        Namespace=settings.cloudwatch_metrics_namespace,
        MetricData=metric_data,
    )
    return metrics
