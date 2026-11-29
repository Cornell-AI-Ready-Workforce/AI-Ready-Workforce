"""Job-queue SLO CloudWatch metric emission (audit #25).

Permanently-failed jobs and stale leases were surfaced only by the on-demand
SLO endpoint — no automated alarm. The worker now publishes those two counts as
CloudWatch metrics so an alarm can page; emission is gated by a config flag so
dev/test never touch AWS.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.core.principal_context import get_current_principal
from app.services import job_dispatch
from app.services import job_queue_metrics as jqm


def test_collect_reads_failed_permanent_and_stale_leases(monkeypatch):
    monkeypatch.setattr(
        jqm,
        "get_queue_runtime_metrics",
        lambda t: {"queue_failed_permanent_unrecovered_recent_count": 3, "queue_oldest_pending_age_seconds": 181},
    )
    monkeypatch.setattr(jqm, "get_worker_health", lambda t: SimpleNamespace(stale_leases=2))

    assert jqm.collect_job_queue_slo_metrics("tenant_a") == {
        "FailedPermanentUnrecoveredRecent": 3,
        "StaleLeases": 2,
        "OldestPendingAge": 181,
    }


def test_emit_is_noop_when_disabled():
    calls: list[dict] = []
    client = SimpleNamespace(put_metric_data=lambda **kwargs: calls.append(kwargs))
    settings = SimpleNamespace(
        cloudwatch_metrics_enabled=False, cloudwatch_metrics_namespace="AIW/JobQueue"
    )

    result = jqm.emit_job_queue_slo_metrics("tenant_a", client=client, settings=settings)

    assert result is None
    assert calls == []


def test_emit_publishes_counts_and_pending_age_when_enabled(monkeypatch):
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda **kw: [])
    monkeypatch.setattr(
        jqm,
        "get_queue_runtime_metrics",
        lambda t: {"queue_failed_permanent_unrecovered_recent_count": 1, "queue_oldest_pending_age_seconds": 181},
    )
    monkeypatch.setattr(jqm, "get_worker_health", lambda t: SimpleNamespace(stale_leases=0))
    calls: list[dict] = []
    client = SimpleNamespace(put_metric_data=lambda **kwargs: calls.append(kwargs))
    settings = SimpleNamespace(
        cloudwatch_metrics_enabled=True, cloudwatch_metrics_namespace="AIW/JobQueue"
    )

    result = jqm.emit_job_queue_slo_metrics("tenant_a", client=client, settings=settings)

    assert result == {"FailedPermanentUnrecoveredRecent": 1, "StaleLeases": 0, "OldestPendingAge": 181}
    assert len(calls) == 1
    put = calls[0]
    assert put["Namespace"] == "AIW/JobQueue"
    by_name = {d["MetricName"]: d for d in put["MetricData"] if d.get("Dimensions")}
    assert set(by_name) == {"FailedPermanentUnrecoveredRecent", "StaleLeases", "OldestPendingAge"}
    for metric in by_name.values():
        assert metric["Dimensions"] == [{"Name": "TenantId", "Value": "tenant_a"}]
    assert by_name["StaleLeases"]["Unit"] == "Count"
    assert by_name["FailedPermanentUnrecoveredRecent"]["Unit"] == "Count"
    assert by_name["FailedPermanentUnrecoveredRecent"]["Value"] == 1.0
    assert by_name["OldestPendingAge"]["Unit"] == "Seconds"
    assert by_name["OldestPendingAge"]["Value"] == 181.0
    assert put["MetricData"][-1] == {"MetricName": "OldestPendingAge", "Value": 181.0, "Unit": "Seconds"}


@pytest.mark.parametrize("tenants", [[], ["tenant_a", "tenant_b"]])
def test_emit_aggregates_every_dispatch_tenant_under_its_principal(monkeypatch, tenants):
    def discover(*, limit):
        assert limit is None  # Metrics must include tenants beyond the next claim batch.
        return tenants

    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", discover)
    seen = []

    def collect(tenant):
        principal = get_current_principal()
        assert principal.tenant_id == tenant
        assert principal.actor_type == "worker"
        seen.append(tenant)
        return {"OldestPendingAge": 200 if tenant == "tenant_b" else 10}

    monkeypatch.setattr(jqm, "collect_job_queue_slo_metrics", collect)
    calls = []
    jqm.emit_job_queue_slo_metrics(
        None,
        client=SimpleNamespace(put_metric_data=lambda **kw: calls.append(kw)),
        settings=SimpleNamespace(cloudwatch_metrics_enabled=True, cloudwatch_metrics_namespace="AIW/JobQueue"),
    )
    assert sorted(seen) == tenants
    assert calls[0]["MetricData"][-1] == {
        "MetricName": "OldestPendingAge", "Value": 200.0 if tenants else 0.0, "Unit": "Seconds",
    }


def test_emit_does_not_publish_zero_when_a_tenant_query_fails(monkeypatch):
    monkeypatch.setattr(job_dispatch, "list_tenants_with_pending_jobs", lambda **kw: ["tenant_a", "tenant_b"])

    def collect(tenant):
        if tenant == "tenant_b":
            raise RuntimeError("database unavailable")
        return {"OldestPendingAge": 0}

    monkeypatch.setattr(jqm, "collect_job_queue_slo_metrics", collect)
    calls = []
    with pytest.raises(RuntimeError, match="database unavailable"):
        jqm.emit_job_queue_slo_metrics(
            "tenant_a",
            client=SimpleNamespace(put_metric_data=lambda **kw: calls.append(kw)),
            settings=SimpleNamespace(cloudwatch_metrics_enabled=True, cloudwatch_metrics_namespace="AIW/JobQueue"),
        )
    assert calls == []
