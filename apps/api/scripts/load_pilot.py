from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from threading import local

import requests

from scripts.remote_gate_auth import (
    RemoteGateAuth,
    add_remote_gate_auth_arguments,
    resolve_remote_gate_auth,
    validate_deployed_staff_session,
)

_REQUEST_SESSIONS = local()


@dataclass(frozen=True)
class EndpointSpec:
    name: str
    method: str
    path: str
    expected_status: int
    role: str | None = None


def _request_session() -> requests.Session:
    session = getattr(_REQUEST_SESSIONS, "session", None)
    if session is None:
        session = requests.Session()
        _REQUEST_SESSIONS.session = session
    return session


def _percentile(values: list[float], p: float) -> float:
    if not values:
        raise RuntimeError("load-pilot: cannot compute percentile of empty series")
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int((p / 100.0) * len(ordered)) - 1))
    return ordered[rank]


def _issue_token(base_url: str, bootstrap_token: str, tenant_id: str, role: str, user_id: str) -> str:
    response = requests.post(
        f"{base_url}/v1/auth/token",
        headers={"X-Bootstrap-Token": bootstrap_token},
        json={"role": role, "user_id": user_id, "tenant_id": tenant_id, "expires_in_seconds": 3600},
        timeout=10,
    )
    if response.status_code != 201:
        raise RuntimeError(f"load-pilot: issue_token failed role={role} status={response.status_code} body={response.text[:500]}")
    payload = response.json()
    return str(payload["access_token"])


def _run_request(base_url: str, endpoint: EndpointSpec, tokens: dict[str, str], timeout: float) -> tuple[str, int, float]:
    headers: dict[str, str] = {}
    if endpoint.role is not None:
        headers["Authorization"] = f"Bearer {tokens[endpoint.role]}"

    started = time.perf_counter()
    response = _request_session().request(
        endpoint.method,
        f"{base_url}{endpoint.path}",
        headers=headers,
        timeout=timeout,
    )
    latency_ms = (time.perf_counter() - started) * 1000.0
    return endpoint.name, response.status_code, latency_ms


def _build_endpoints() -> list[EndpointSpec]:
    return [
        EndpointSpec(name="health", method="GET", path="/health", expected_status=200),
        EndpointSpec(name="meta_version", method="GET", path="/v1/meta/version", expected_status=200),
        EndpointSpec(name="cases_list", method="GET", path="/v1/cases", expected_status=200, role="hiring_specialist"),
        EndpointSpec(name="task_families_list", method="GET", path="/v1/task-families?limit=20", expected_status=200, role="hiring_specialist"),
        EndpointSpec(name="sessions_list", method="GET", path="/v1/sessions?limit=20", expected_status=200, role="hiring_specialist"),
        EndpointSpec(name="jobs_list", method="GET", path="/v1/jobs", expected_status=200, role="admin"),
        EndpointSpec(name="jobs_stale_leases", method="GET", path="/v1/jobs/stale-leases", expected_status=200, role="admin"),
        EndpointSpec(name="workers_health", method="GET", path="/v1/workers/health", expected_status=200, role="admin"),
        EndpointSpec(name="audit_logs", method="GET", path="/v1/audit-logs", expected_status=200, role="admin"),
        EndpointSpec(name="slo_probes", method="GET", path="/v1/slo/probes?cache_ttl_seconds=5", expected_status=200, role="admin"),
    ]


def _prewarm_cached_endpoints(base_url: str, endpoints: list[EndpointSpec], tokens: dict[str, str], timeout: float) -> None:
    for endpoint in endpoints:
        if "cache_ttl_seconds=" not in endpoint.path:
            continue
        name, status_code, _latency_ms = _run_request(base_url, endpoint, tokens, timeout)
        if status_code != endpoint.expected_status:
            raise RuntimeError(
                f"load-pilot: cache prewarm failed endpoint={name} status={status_code} expected={endpoint.expected_status}"
            )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run pilot-envelope load checks and enforce p95 latency SLO gates.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--bootstrap-token", default="aiw-bootstrap-dev")
    parser.add_argument("--tenant-id", default="tenant_load")
    parser.add_argument("--samples", type=int, default=240)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--max-p95-ms", type=float, default=500.0)
    parser.add_argument("--request-timeout", type=float, default=10.0)
    add_remote_gate_auth_arguments(parser)
    return parser


def _resolve_load_tokens(
    *,
    auth: RemoteGateAuth,
    base_url: str,
    bootstrap_token: str,
    tenant_id: str,
    token_issuer: Callable[[str, str, str, str, str], str] = _issue_token,
) -> dict[str, str]:
    if auth.mode == "deployed-staff":
        if auth.staff_token is None:
            raise RuntimeError("load-pilot: deployed-staff mode missing resolved token")
        return {
            "admin": auth.staff_token,
            "hiring_specialist": auth.staff_token,
        }
    return {
        "admin": token_issuer(
            base_url,
            bootstrap_token,
            tenant_id,
            "admin",
            "load_admin",
        ),
        "hiring_specialist": token_issuer(
            base_url,
            bootstrap_token,
            tenant_id,
            "hiring_specialist",
            "load_hiring_specialist",
        ),
    }


def main() -> int:
    args = _build_parser().parse_args()
    auth = resolve_remote_gate_auth(args)

    if args.samples <= 0:
        raise RuntimeError("load-pilot: --samples must be > 0")
    if args.concurrency <= 0:
        raise RuntimeError("load-pilot: --concurrency must be > 0")

    base_url = args.base_url.rstrip("/")
    endpoints = _build_endpoints()
    report_mode = (
        "deployed-staff-full" if auth.mode == "deployed-staff" else "bootstrap-full"
    )
    print(f"load-pilot: mode={report_mode}")
    if auth.mode == "deployed-staff":
        print(
            "load-pilot: SKIP step=issue_admin_token "
            f"mode={report_mode} "
            "reason=using_operator_supplied_deployed_staff_token"
        )
        print(
            "load-pilot: SKIP step=issue_hiring_specialist_token "
            f"mode={report_mode} "
            "reason=using_operator_supplied_deployed_staff_token"
        )
        if auth.staff_token is None:
            raise RuntimeError("load-pilot: deployed-staff mode missing resolved token")
        print(f"load-pilot: RUN step=validate_deployed_staff_session mode={report_mode}")
        validate_deployed_staff_session(
            base_url=base_url,
            token=auth.staff_token,
            tenant_id=args.tenant_id,
        )
        tokens = _resolve_load_tokens(
            auth=auth,
            base_url=base_url,
            bootstrap_token=args.bootstrap_token,
            tenant_id=args.tenant_id,
        )
    else:
        print(f"load-pilot: RUN step=issue_admin_token mode={report_mode}")
        admin_token = _issue_token(
            base_url,
            args.bootstrap_token,
            args.tenant_id,
            "admin",
            "load_admin",
        )
        print(f"load-pilot: RUN step=issue_hiring_specialist_token mode={report_mode}")
        hiring_specialist_token = _issue_token(
            base_url,
            args.bootstrap_token,
            args.tenant_id,
            "hiring_specialist",
            "load_hiring_specialist",
        )
        tokens = {
            "admin": admin_token,
            "hiring_specialist": hiring_specialist_token,
        }

    print(f"load-pilot: RUN step=prewarm_cached_endpoints mode={report_mode}")
    _prewarm_cached_endpoints(base_url, endpoints, tokens, args.request_timeout)

    request_plan: list[EndpointSpec] = [endpoints[i % len(endpoints)] for i in range(args.samples)]
    latencies: dict[str, list[float]] = {endpoint.name: [] for endpoint in endpoints}
    failures: list[str] = []
    submitted_names = {endpoint.name for endpoint in request_plan}
    for endpoint_name in sorted(submitted_names):
        print(f"load-pilot: RUN step={endpoint_name} mode={report_mode}")

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = {
            pool.submit(
                _run_request,
                base_url,
                endpoint,
                tokens,
                args.request_timeout,
            ): endpoint
            for endpoint in request_plan
        }
        for future in as_completed(futures):
            endpoint = futures[future]
            try:
                name, status_code, latency_ms = future.result()
            except Exception as exc:
                failures.append(
                    f"{endpoint.name}: request_error={type(exc).__name__}"
                )
                continue
            latencies[name].append(latency_ms)

            expected = next(endpoint.expected_status for endpoint in endpoints if endpoint.name == name)
            if status_code != expected:
                failures.append(f"{name}: status={status_code} expected={expected}")

    if failures:
        unique_failures = sorted(set(failures))
        raise RuntimeError(f"load-pilot: endpoint failures detected: {unique_failures[:10]}")

    p95_by_endpoint: dict[str, float] = {}
    for endpoint in endpoints:
        series = latencies[endpoint.name]
        if not series:
            raise RuntimeError(f"load-pilot: no samples collected for {endpoint.name}")
        p95_by_endpoint[endpoint.name] = round(_percentile(series, 95), 2)

    all_samples = [value for values in latencies.values() for value in values]
    aggregate = {
        "count": len(all_samples),
        "mean_ms": round(statistics.fmean(all_samples), 2),
        "p95_ms": round(_percentile(all_samples, 95), 2),
    }

    print("load-pilot: summary")
    print(f"load-pilot: aggregate count={aggregate['count']} mean_ms={aggregate['mean_ms']} p95_ms={aggregate['p95_ms']}")
    for endpoint_name in sorted(p95_by_endpoint):
        print(f"load-pilot: endpoint={endpoint_name} p95_ms={p95_by_endpoint[endpoint_name]}")

    breaching = {name: value for name, value in p95_by_endpoint.items() if value > args.max_p95_ms}
    if breaching:
        raise RuntimeError(f"load-pilot: p95 gate failed threshold={args.max_p95_ms} breaches={breaching}")

    print(f"load-pilot: PASS (p95 <= {args.max_p95_ms}ms for all monitored endpoints)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"load-pilot: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
