from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import event

from app.db.session import SessionLocal, engine
from app.models.jobs import JobRunModel
from app.schemas.jobs import SLOProbeResult
from app.services import slo
from app.services.jobs import get_queue_runtime_metrics
from app.services.evaluator_conformance_artifacts import (
    EvaluatorConformanceScan,
    EvaluatorConformanceViolation,
)


def _insert_job(
    *,
    tenant_id: str = "tenant_a",
    completed_delta: timedelta,
    status: str,
    job_type: str = "score",
    duration_seconds: int = 60,
) -> None:
    now = datetime.now(timezone.utc)
    completed_at = now - completed_delta
    created_at = completed_at - timedelta(seconds=duration_seconds)
    with SessionLocal() as db:
        db.add(
            JobRunModel(
                id=str(uuid4()),
                tenant_id=tenant_id,
                created_by="admin_1",
                job_type=job_type,
                target_type="session",
                target_id=str(uuid4()),
                status=status,
                request_payload={},
                result_payload={"ok": True} if status == "completed" else None,
                error_code="evaluator_schema_invalid" if status == "failed_permanent" else None,
                error_detail="Evaluator JSON did not match the score schema." if status == "failed_permanent" else None,
                attempt_count=1,
                max_attempts=2,
                idempotency_scope=None,
                idempotency_key=None,
                created_at=created_at,
                updated_at=completed_at,
                started_at=completed_at - timedelta(seconds=30),
                completed_at=completed_at,
                next_attempt_at=None,
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        db.commit()


def _insert_failed_job(*, tenant_id: str = "tenant_a", completed_delta: timedelta) -> None:
    _insert_job(tenant_id=tenant_id, completed_delta=completed_delta, status="failed_permanent")


def _insert_completed_job(
    *,
    tenant_id: str = "tenant_a",
    completed_delta: timedelta,
    duration_seconds: int = 60,
) -> None:
    _insert_job(
        tenant_id=tenant_id,
        completed_delta=completed_delta,
        status="completed",
        duration_seconds=duration_seconds,
    )


def test_slo_probes_requires_admin_role(client, candidate_headers):
    response = client.get("/v1/slo/probes", headers=candidate_headers)
    assert response.status_code == 403


def test_slo_probes_returns_probe_statuses(client, admin_headers):
    response = client.get("/v1/slo/probes", headers=admin_headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["overall_status"] in {"ok", "degraded"}
    assert set(payload["probes"]) == {
        "database", "audit_chain", "memory_eval", "queue_runtime", "evaluator_conformance_artifacts",
    }

    queue_detail = payload["probes"]["queue_runtime"]["detail"]
    assert "queue_backlog_count" in queue_detail
    assert "queue_oldest_pending_age_seconds" in queue_detail
    assert "queue_retrying_count" in queue_detail
    assert "queue_failed_permanent_count" in queue_detail
    assert "queue_failed_permanent_recent_count" in queue_detail
    assert "queue_failed_permanent_unrecovered_recent_count" in queue_detail
    assert "queue_failed_permanent_recent_window_seconds" in queue_detail
    assert "queue_inflight_leased_count" in queue_detail
    assert "queue_completed_recent_count" in queue_detail
    assert "queue_completed_recent_p95_seconds" in queue_detail
    assert "queue_completed_recent_window_seconds" in queue_detail
    assert "queue_completion_p95_target_seconds" in queue_detail
    evaluator_detail = payload["probes"]["evaluator_conformance_artifacts"]["detail"]
    assert "score_result_count" in evaluator_detail
    assert "report_count" in evaluator_detail
    assert "violation_count" in evaluator_detail
    assert "artifacts_present" in evaluator_detail


def test_queue_runtime_metrics_aggregate_without_loading_job_payloads(client):
    statements: list[str] = []

    def capture_sql(_conn, _cursor, statement, _parameters, _context, _many):
        if "job_runs" in statement.lower():
            statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", capture_sql)
    try:
        get_queue_runtime_metrics("tenant_a")
    finally:
        event.remove(engine, "before_cursor_execute", capture_sql)

    assert statements
    assert all("job_runs.request_payload" not in statement for statement in statements)


def test_slo_probe_cache_reuses_snapshot(monkeypatch):
    slo._SLO_PROBE_CACHE.clear()
    calls = {"database": 0}

    def database_probe():
        calls["database"] += 1
        return SLOProbeResult(status="ok", latency_ms=1, detail={"call": calls["database"]})

    def tenant_probe(_tenant_id: str):
        return SLOProbeResult(status="ok", latency_ms=1, detail={})

    monkeypatch.setattr("app.services.slo._probe_database", database_probe)
    monkeypatch.setattr("app.services.slo._probe_audit_chain", tenant_probe)
    monkeypatch.setattr("app.services.slo._probe_queue_runtime", tenant_probe)
    monkeypatch.setattr("app.services.slo._probe_evaluator_conformance_artifacts", tenant_probe)
    monkeypatch.setattr("app.services.slo._probe_memory_eval", lambda: SLOProbeResult(status="ok", latency_ms=1, detail={}))

    first = slo.run_slo_probes("tenant_a", cache_ttl_seconds=10)
    second = slo.run_slo_probes("tenant_a", cache_ttl_seconds=10)

    assert calls["database"] == 1
    assert first.probes["database"].detail["call"] == 1
    assert second.probes["database"].detail["call"] == 1
    slo._SLO_PROBE_CACHE.clear()


def test_evaluator_conformance_slo_reports_clean_scan(client, admin_headers, monkeypatch):
    def clean_scan(*, tenant_id: str):
        assert tenant_id == "tenant_a"
        return EvaluatorConformanceScan(score_result_count=3, report_count=3, violations=[])

    monkeypatch.setattr("app.services.slo.scan_score_evaluator_conformance_artifacts", clean_scan)

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    probe = response.json()["probes"]["evaluator_conformance_artifacts"]
    assert probe["status"] == "ok"
    assert probe["detail"]["score_result_count"] == 3
    assert probe["detail"]["report_count"] == 3
    assert probe["detail"]["violation_count"] == 0
    assert probe["detail"]["artifacts_present"] is True


def test_evaluator_conformance_slo_degrades_on_artifact_violation(client, admin_headers, monkeypatch):
    def dirty_scan(*, tenant_id: str):
        assert tenant_id == "tenant_a"
        return EvaluatorConformanceScan(
            score_result_count=2,
            report_count=2,
            violations=[
                EvaluatorConformanceViolation(
                    score_result_id="score-1",
                    session_id="session-1",
                    artifact_type="report",
                    reasons=["llm_parse_failure:sql_quality", "dimension_unrepaired_failures:1"],
                )
            ],
        )

    monkeypatch.setattr("app.services.slo.scan_score_evaluator_conformance_artifacts", dirty_scan)

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()
    probe = payload["probes"]["evaluator_conformance_artifacts"]
    assert payload["overall_status"] == "degraded"
    assert probe["status"] == "degraded"
    assert probe["detail"]["violation_count"] == 1
    assert probe["detail"]["first_violation_artifact_type"] == "report"
    assert probe["detail"]["first_violation_session_id"] == "session-1"
    assert "llm_parse_failure:sql_quality" in probe["detail"]["first_violation_reasons"]


def test_queue_runtime_slo_keeps_old_failures_as_history(client, admin_headers):
    _insert_failed_job(completed_delta=timedelta(hours=3))

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    queue_probe = response.json()["probes"]["queue_runtime"]
    assert queue_probe["status"] == "ok"
    assert queue_probe["detail"]["queue_failed_permanent_count"] == 1
    assert queue_probe["detail"]["queue_failed_permanent_recent_count"] == 0
    assert queue_probe["detail"]["queue_failed_permanent_unrecovered_recent_count"] == 0


def test_queue_runtime_slo_degrades_on_recent_permanent_failure(client, admin_headers):
    _insert_failed_job(completed_delta=timedelta(minutes=10))

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    queue_probe = response.json()["probes"]["queue_runtime"]
    assert queue_probe["status"] == "degraded"
    assert queue_probe["detail"]["queue_failed_permanent_count"] == 1
    assert queue_probe["detail"]["queue_failed_permanent_recent_count"] == 1
    assert queue_probe["detail"]["queue_failed_permanent_unrecovered_recent_count"] == 1


def test_queue_runtime_slo_recovers_after_later_successful_job(client, admin_headers):
    _insert_failed_job(completed_delta=timedelta(minutes=10))
    _insert_completed_job(completed_delta=timedelta(minutes=1))

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    queue_probe = response.json()["probes"]["queue_runtime"]
    assert queue_probe["status"] == "ok"
    assert queue_probe["detail"]["queue_failed_permanent_count"] == 1
    assert queue_probe["detail"]["queue_failed_permanent_recent_count"] == 1
    assert queue_probe["detail"]["queue_failed_permanent_unrecovered_recent_count"] == 0


def test_queue_runtime_metrics_match_recovery_to_the_failed_job_type(client):
    # Two failures before their type's newest success, one after it, and one type without a success.
    for minutes in (40, 30, 5):
        _insert_job(completed_delta=timedelta(minutes=minutes), status="failed_permanent")
    for minutes in (20, 10):
        _insert_completed_job(completed_delta=timedelta(minutes=minutes))
    _insert_job(completed_delta=timedelta(minutes=30), status="failed_permanent", job_type="generate")
    _insert_job(tenant_id="tenant_b", completed_delta=timedelta(minutes=1), status="completed", job_type="generate")

    metrics = get_queue_runtime_metrics("tenant_a")

    assert metrics["queue_failed_permanent_recent_count"] == 4
    assert metrics["queue_failed_permanent_unrecovered_recent_count"] == 2
    assert metrics["queue_completed_recent_count"] == 2


def test_queue_runtime_metrics_do_not_repeat_the_success_lookup_per_failure(client):
    statements: list[tuple[str, object]] = []

    def capture_sql(_conn, _cursor, statement, parameters, _context, _many):
        if "backlog_count" in statement:
            statements.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture_sql)
    try:
        get_queue_runtime_metrics("tenant_a")
    finally:
        event.remove(engine, "before_cursor_execute", capture_sql)

    statement, parameters = statements[0]
    with engine.connect() as connection:
        plan = connection.exec_driver_sql(f"EXPLAIN {statement}", parameters).scalars().all()
    assert not any("SubPlan" in line for line in plan)


def test_queue_runtime_slo_reports_recent_completion_p95(client, admin_headers):
    _insert_completed_job(completed_delta=timedelta(minutes=12), duration_seconds=20)
    _insert_completed_job(completed_delta=timedelta(minutes=8), duration_seconds=60)
    _insert_completed_job(completed_delta=timedelta(minutes=4), duration_seconds=90)

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    queue_probe = response.json()["probes"]["queue_runtime"]
    assert queue_probe["status"] == "ok"
    assert queue_probe["detail"]["queue_completed_recent_count"] == 3
    assert queue_probe["detail"]["queue_completed_recent_p95_seconds"] == 90
    assert queue_probe["detail"]["queue_completion_p95_target_seconds"] == 120


def test_queue_runtime_slo_degrades_when_recent_completion_p95_exceeds_target(client, admin_headers):
    _insert_completed_job(completed_delta=timedelta(minutes=4), duration_seconds=130)

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    payload = response.json()
    queue_probe = payload["probes"]["queue_runtime"]
    assert payload["overall_status"] == "degraded"
    assert queue_probe["status"] == "degraded"
    assert queue_probe["detail"]["queue_completed_recent_count"] == 1
    assert queue_probe["detail"]["queue_completed_recent_p95_seconds"] == 130


def test_queue_runtime_slo_ignores_old_slow_completion_for_p95(client, admin_headers):
    _insert_completed_job(completed_delta=timedelta(hours=3), duration_seconds=600)

    response = client.get("/v1/slo/probes", headers=admin_headers)

    assert response.status_code == 200
    queue_probe = response.json()["probes"]["queue_runtime"]
    assert queue_probe["status"] == "ok"
    assert queue_probe["detail"]["queue_completed_recent_count"] == 0
    assert queue_probe["detail"]["queue_completed_recent_p95_seconds"] == 0
