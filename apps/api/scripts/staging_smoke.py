from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import Any

import requests

from scripts.assessment_run_smoke import DEFAULT_MANIFEST, score_assigned_run, wait_for_worker
from scripts.generation_tooling import PipelineClient
from scripts.remote_gate_auth import (
    RemoteGateAuth,
    add_remote_gate_auth_arguments,
    bootstrap_user_id,
    resolve_remote_gate_auth,
    validate_deployed_staff_session,
)
from scripts.seed_bundles import SeedEnvironment, operator_client, seed_bundle


BOOTSTRAP_ONLY_SMOKE_STEPS = (
    "issue_admin_token",
    "issue_hiring_specialist_token",
    "seed_bundle",
    "score_assigned_run",
)
_SMOKE_STEP_ORDER = (
    "health",
    "meta_version",
    "issue_admin_token",
    "issue_hiring_specialist_token",
    "validate_deployed_staff_session",
    "workers_health",
    "seed_bundle",
    "score_assigned_run",
    "list_assessment_runs",
    "list_audit_logs",
    "verify_audit_logs",
    "slo_probes",
    "jobs_stale_leases",
)


@dataclass(frozen=True)
class SkippedSmokeStep:
    step: str
    reason: str


@dataclass(frozen=True)
class SmokeStepSelection:
    mode: str
    run_steps: tuple[str, ...]
    skipped_steps: tuple[SkippedSmokeStep, ...]


@dataclass
class SmokeRunReport:
    selection: SmokeStepSelection
    ran_steps: list[str]

    @classmethod
    def start(cls, selection: SmokeStepSelection) -> SmokeRunReport:
        print(f"staging smoke: mode={selection.mode}")
        for skipped in selection.skipped_steps:
            print(
                f"staging smoke: SKIP step={skipped.step} "
                f"mode={selection.mode} reason={skipped.reason}"
            )
        return cls(selection=selection, ran_steps=[])

    def record_run(self, step: str) -> None:
        if step not in self.selection.run_steps:
            raise RuntimeError(f"smoke report received unselected step: {step}")
        if step in self.ran_steps:
            raise RuntimeError(f"smoke report received duplicate step: {step}")
        self.ran_steps.append(step)
        print(f"staging smoke: RUN step={step} mode={self.selection.mode}")

    def require_all_ran(self) -> None:
        missing = [
            step
            for step in self.selection.run_steps
            if step not in self.ran_steps
        ]
        if missing:
            raise RuntimeError(f"smoke report missing run steps: {missing}")


def _select_smoke_steps(auth: RemoteGateAuth) -> SmokeStepSelection:
    if auth.mode == "bootstrap":
        return SmokeStepSelection(
            mode="bootstrap-full",
            run_steps=tuple(
                step
                for step in _SMOKE_STEP_ORDER
                if step != "validate_deployed_staff_session"
            ),
            skipped_steps=(),
        )
    skipped = tuple(
        SkippedSmokeStep(step=step, reason="bootstrap_auth_disabled_using_operator_supplied_staff_token")
        for step in BOOTSTRAP_ONLY_SMOKE_STEPS
    )
    return SmokeStepSelection(
        mode="deployed-staff-subset",
        run_steps=tuple(
            step
            for step in _SMOKE_STEP_ORDER
            if step not in BOOTSTRAP_ONLY_SMOKE_STEPS
        ),
        skipped_steps=skipped,
    )


def _emit_smoke_report(selection: SmokeStepSelection) -> None:
    report = SmokeRunReport.start(selection)
    for step in selection.run_steps:
        report.record_run(step)


def _require_ok(response: requests.Response, *, step: str, expected_status: int) -> dict[str, Any]:
    if response.status_code != expected_status:
        raise RuntimeError(
            f"{step} failed: status={response.status_code} expected={expected_status}"
        )
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"{step} failed: expected JSON object response")
    return payload


def _issue_token(
    *,
    base_url: str,
    bootstrap_token: str,
    role: str,
    tenant_id: str,
    user_id: str,
) -> str:
    token_payload = _require_ok(
        requests.post(
            f"{base_url}/v1/auth/token",
            headers={"X-Bootstrap-Token": bootstrap_token},
            json={"role": role, "user_id": user_id, "tenant_id": tenant_id, "expires_in_seconds": 3600},
            timeout=10,
        ),
        step=f"issue_token_{role}",
        expected_status=201,
    )
    return str(token_payload["access_token"])


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run staging smoke checks against AI-Ready Workforce API.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--bootstrap-token", default="aiw-bootstrap-dev")
    parser.add_argument("--tenant-id", default="tenant_smoke")
    parser.add_argument("--admin-user-id")
    parser.add_argument("--hiring-specialist-user-id")
    add_remote_gate_auth_arguments(parser)
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    auth = resolve_remote_gate_auth(args)
    selection = _select_smoke_steps(auth)
    report = SmokeRunReport.start(selection)

    base_url = args.base_url.rstrip("/")

    report.record_run("health")
    _require_ok(requests.get(f"{base_url}/health", timeout=10), step="health", expected_status=200)
    report.record_run("meta_version")
    version = _require_ok(requests.get(f"{base_url}/v1/meta/version", timeout=10),
                          step="meta_version", expected_status=200)

    if auth.mode == "bootstrap":
        environment = SeedEnvironment()
        environment.check_version(base_url, version)
        report.record_run("issue_admin_token")
        admin_token = _issue_token(
            base_url=base_url,
            bootstrap_token=args.bootstrap_token,
            role="admin",
            tenant_id=args.tenant_id,
            user_id=args.admin_user_id or bootstrap_user_id(args.tenant_id, "admin", default="smoke_admin"),
        )
        report.record_run("issue_hiring_specialist_token")
        reviewer_token = _issue_token(
            base_url=base_url,
            bootstrap_token=args.bootstrap_token,
            role="hiring_specialist",
            tenant_id=args.tenant_id,
            user_id=args.hiring_specialist_user_id or bootstrap_user_id(
                args.tenant_id, "hiring_specialist", default="smoke_hiring_specialist",
            ),
        )
    else:
        if auth.staff_token is None:
            raise RuntimeError("deployed-staff mode missing resolved token")
        report.record_run("validate_deployed_staff_session")
        validate_deployed_staff_session(
            base_url=base_url,
            token=auth.staff_token,
            tenant_id=args.tenant_id,
        )
        admin_token = auth.staff_token
        reviewer_token = auth.staff_token

    admin = PipelineClient(base_url=base_url, token=admin_token)
    report.record_run("workers_health")
    wait_for_worker(admin)

    assigned = None
    if auth.mode == "bootstrap":
        report.record_run("seed_bundle")
        assigned = seed_bundle(operator_client(base_url), DEFAULT_MANIFEST, args.tenant_id, admin=admin,
                               smoke=True, environment=environment)
        report.record_run("score_assigned_run")
        result = score_assigned_run(admin, assigned["run_id"], base_url=base_url)
        print(f"staging smoke: score job {result['score_job_id']} completed")

    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    reviewer_headers = {"Authorization": f"Bearer {reviewer_token}"}

    report.record_run("list_assessment_runs")
    runs = _require_ok(
        requests.get(f"{base_url}/v1/assessment-runs", headers=reviewer_headers, timeout=10),
        step="list_assessment_runs",
        expected_status=200,
    )["items"]
    if assigned is not None and not any(
        run["id"] == assigned["run_id"]
        and run["task_family_id"] == assigned["task_family_id"]
        and run["status"] == "active"
        for run in runs
    ):
        raise RuntimeError("the assigned scenario has no active run visible to the hiring specialist")

    report.record_run("list_audit_logs")
    _require_ok(
        requests.get(
            f"{base_url}/v1/audit-logs",
            headers=admin_headers,
            timeout=10,
        ),
        step="list_audit_logs",
        expected_status=200,
    )
    report.record_run("verify_audit_logs")
    audit = _require_ok(
        requests.get(
            f"{base_url}/v1/audit-logs/verify",
            headers=admin_headers,
            timeout=10,
        ),
        step="verify_audit_logs",
        expected_status=200,
    )
    if audit.get("valid") is not True:
        raise RuntimeError("verify_audit_logs failed: expected a valid audit chain")
    report.record_run("slo_probes")
    probes = _require_ok(
        requests.get(
            f"{base_url}/v1/slo/probes",
            headers=admin_headers,
            timeout=10,
        ),
        step="slo_probes",
        expected_status=200,
    )
    if probes.get("overall_status") != "ok":
        raise RuntimeError("slo_probes failed: expected overall_status=ok")
    report.record_run("jobs_stale_leases")
    leases = _require_ok(
        requests.get(
            f"{base_url}/v1/jobs/stale-leases",
            headers=admin_headers,
            timeout=10,
        ),
        step="jobs_stale_leases",
        expected_status=200,
    )

    if leases.get("items") != []:
        raise RuntimeError("jobs_stale_leases failed: expected an empty lease list")
    report.require_all_ran()
    verdict = "FULL PASS" if auth.mode == "bootstrap" else "SUBSET PASS"
    print(f"staging smoke: {verdict} mode={selection.mode}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except requests.RequestException as exc:
        print(f"staging smoke: FAIL ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(1)
    except Exception as exc:
        print(f"staging smoke: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
