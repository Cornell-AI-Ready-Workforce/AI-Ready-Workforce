from __future__ import annotations

from pathlib import Path
from threading import Lock
from time import monotonic, perf_counter

from sqlalchemy import text

from app.db.session import SessionLocal
from app.schemas.jobs import SLOProbeResponse, SLOProbeResult
from app.services.audit_integrity import verify_audit_chain
from app.services.evaluator_conformance_artifacts import scan_score_evaluator_conformance_artifacts
from app.services.jobs import get_queue_runtime_metrics
from app.services.memory_eval import run_memory_benchmark_fixture
from app.services.score_drift import run_benchmark_fixture
from app.repositories.store import store

_SLO_PROBE_CACHE: dict[str, tuple[float, SLOProbeResponse]] = {}
_SLO_PROBE_CACHE_LOCK = Lock()


def _probe_database() -> SLOProbeResult:
    started = perf_counter()
    with SessionLocal() as db:
        value = db.execute(text("SELECT 1")).scalar_one()
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    return SLOProbeResult(status="ok", latency_ms=latency_ms, detail={"select_1": int(value)})


def _probe_audit_chain(tenant_id: str) -> SLOProbeResult:
    started = perf_counter()
    tenant_entries = store.audit_logs.values_where(tenant_id=tenant_id)
    result = verify_audit_chain(tenant_entries)
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    status = "ok" if result.valid else "degraded"
    return SLOProbeResult(
        status=status,
        latency_ms=latency_ms,
        detail={
            "valid": result.valid,
            "checked_entries": result.checked_entries,
            "error_code": result.error_code,
            "error_detail": result.error_detail,
            "failed_index": result.failed_index,
        },
    )


def _probe_score_drift() -> SLOProbeResult:
    started = perf_counter()
    fixture_path = Path(__file__).resolve().parents[2] / "fixtures" / "scoring_benchmark.json"
    result = run_benchmark_fixture(fixture_path)
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    status = "ok" if bool(result.get("pass")) else "degraded"
    return SLOProbeResult(
        status=status,
        latency_ms=latency_ms,
        detail={
            "pass": bool(result.get("pass")),
            "checked_cases": int(result.get("checked_cases", 0)),
            "drift_count": int(result.get("drift_count", 0)),
        },
    )


def _probe_memory_eval() -> SLOProbeResult:
    started = perf_counter()
    fixture_path = Path(__file__).resolve().parents[2] / "fixtures" / "memory_benchmark.json"
    result = run_memory_benchmark_fixture(fixture_path)
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    status = "ok" if bool(result.get("pass")) else "degraded"
    return SLOProbeResult(
        status=status,
        latency_ms=latency_ms,
        detail={
            "pass": bool(result.get("pass")),
            "checked_cases": int(result.get("checked_cases", 0)),
            "retrieval_precision_avg": float(result.get("retrieval_precision_avg", 0.0)),
            "retrieval_recall_avg": float(result.get("retrieval_recall_avg", 0.0)),
            "grounding_coverage_avg": float(result.get("grounding_coverage_avg", 0.0)),
            "grounding_leakage_count": int(result.get("grounding_leakage_count", 0)),
        },
    )


def _probe_queue_runtime(tenant_id: str) -> SLOProbeResult:
    started = perf_counter()
    metrics = get_queue_runtime_metrics(tenant_id)
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    completion_p95_ok = (
        metrics["queue_completed_recent_count"] == 0
        or metrics["queue_completed_recent_p95_seconds"] <= metrics["queue_completion_p95_target_seconds"]
    )
    status = "ok" if metrics["queue_failed_permanent_unrecovered_recent_count"] == 0 and completion_p95_ok else "degraded"
    return SLOProbeResult(status=status, latency_ms=latency_ms, detail=metrics)


def get_queue_runtime_probe(tenant_id: str) -> SLOProbeResult:
    return _probe_queue_runtime(tenant_id)


def _probe_evaluator_conformance_artifacts(tenant_id: str) -> SLOProbeResult:
    started = perf_counter()
    scan = scan_score_evaluator_conformance_artifacts(tenant_id=tenant_id)
    latency_ms = max(1, int((perf_counter() - started) * 1000))
    violation_count = len(scan.violations)
    artifacts_present = scan.score_result_count > 0 or scan.report_count > 0
    status = "ok" if artifacts_present and violation_count == 0 else "degraded"
    first_violation = scan.violations[0] if scan.violations else None
    return SLOProbeResult(
        status=status,
        latency_ms=latency_ms,
        detail={
            "score_result_count": scan.score_result_count,
            "report_count": scan.report_count,
            "violation_count": violation_count,
            "artifacts_present": artifacts_present,
            "first_violation_artifact_type": first_violation.artifact_type if first_violation else None,
            "first_violation_session_id": first_violation.session_id if first_violation else None,
            "first_violation_reasons": first_violation.reasons if first_violation else [],
        },
    )


def _run_uncached_slo_probes(tenant_id: str) -> SLOProbeResponse:
    probes = {
        "database": _probe_database(),
        "audit_chain": _probe_audit_chain(tenant_id),
        "score_drift": _probe_score_drift(),
        "memory_eval": _probe_memory_eval(),
        "queue_runtime": get_queue_runtime_probe(tenant_id),
        "evaluator_conformance_artifacts": _probe_evaluator_conformance_artifacts(tenant_id),
    }
    overall_status = "ok" if all(item.status == "ok" for item in probes.values()) else "degraded"
    return SLOProbeResponse(overall_status=overall_status, probes=probes)


def run_slo_probes(tenant_id: str, *, cache_ttl_seconds: float = 0.0) -> SLOProbeResponse:
    if cache_ttl_seconds <= 0:
        return _run_uncached_slo_probes(tenant_id)

    now = monotonic()
    with _SLO_PROBE_CACHE_LOCK:
        cached = _SLO_PROBE_CACHE.get(tenant_id)
        if cached is not None:
            cached_at, response = cached
            if now - cached_at <= cache_ttl_seconds:
                return response.model_copy(deep=True)

        response = _run_uncached_slo_probes(tenant_id)
        _SLO_PROBE_CACHE[tenant_id] = (monotonic(), response)
        return response.model_copy(deep=True)
