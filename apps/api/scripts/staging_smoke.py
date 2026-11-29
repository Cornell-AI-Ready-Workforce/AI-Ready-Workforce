from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import requests

from app.services.platform_templates import DATA_ANALYST_TEMPLATE_ID
from scripts.remote_gate_auth import (
    RemoteGateAuth,
    add_remote_gate_auth_arguments,
    resolve_remote_gate_auth,
    validate_deployed_staff_session,
)


BOOTSTRAP_ONLY_SMOKE_STEPS = (
    "issue_admin_token",
    "issue_hiring_specialist_token",
)
_SMOKE_STEP_ORDER = (
    "health",
    "meta_version",
    "issue_admin_token",
    "issue_hiring_specialist_token",
    "validate_deployed_staff_session",
    "list_assessment_templates",
    "get_assessment_template",
    "validate_assessment_harness",
    "create_case",
    "validate_case_blueprint",
    "submit_generate_job",
    "generate_job",
    "review_task_family",
    "publish_refused",
    "submit_redteam_job",
    "redteam_job",
    "list_audit_logs",
    "verify_audit_logs",
    "slo_probes",
    "workers_health",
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
            f"{step} failed: status={response.status_code} expected={expected_status} body={response.text[:500]}"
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


def _poll_job(base_url: str, token: str, job_id: str, max_polls: int, interval_seconds: float) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    for _ in range(max_polls):
        status_response = requests.get(f"{base_url}/v1/jobs/{job_id}", headers=headers, timeout=10)
        status_payload = _require_ok(status_response, step="job_status", expected_status=200)
        if "current_step" not in status_payload:
            raise RuntimeError("job_status missing current_step")
        status_value = str(status_payload["status"])
        if status_value in {"completed", "failed_permanent"}:
            result_response = requests.get(f"{base_url}/v1/jobs/{job_id}/result", headers=headers, timeout=10)
            result_payload = _require_ok(result_response, step="job_result", expected_status=200)
            if status_value == "failed_permanent":
                error_code = result_payload.get("result", {}).get("error_code")
                error_detail = result_payload.get("result", {}).get("error_detail")
                raise RuntimeError(f"job failed permanently: code={error_code} detail={error_detail}")
            return result_payload
        time.sleep(interval_seconds)
    raise RuntimeError(f"job polling timeout for job_id={job_id}")


def _publish_payload() -> dict[str, Any]:
    return {
        "approver_note": "publish for canonical data analyst staging smoke",
        "validity_review": {
            "approved": True,
            "job_task_grounding": "Grounded in mid-level Data Analyst retention investigation work.",
            "competency_map": [
                "analytical_correctness",
                "data_evidence_use",
                "sql_query_fluency",
                "communication_clarity",
                "output_verification",
            ],
            "role_level": "mid_level",
            "hr_reviewability": "Reviewer can inspect final memo, SQL trace, AI-use trace, and evidence events.",
            "accommodation_policy": "Timebox and modality adjustments are handled by tenant policy before launch.",
            "ai_use_policy": "Built-in AI only; external AI is prohibited for this assessment smoke.",
            "scoring_boundaries": "Scores describe observed work-sample evidence from this smoke.",
            "reviewer": "staging_smoke",
            "approval_rationale": "Canonical template and harness passed before publication.",
        },
        "governance_policy": {
            "ai_mode": "required",
            "duration_minutes": 75,
            "modality": "data",
            "human_review_threshold": 0.75,
            "candidate_feedback_visibility": "summary",
            "integrity_ai_accommodation_policy": "Built-in AI trace is captured; external AI is prohibited.",
            "retention_audit_policy": "Derived telemetry retained for 30 days; raw content requires explicit opt-in.",
        },
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run staging smoke checks against AI-Ready Workforce API.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--bootstrap-token", default="aiw-bootstrap-dev")
    parser.add_argument("--tenant-id", default="tenant_smoke")
    parser.add_argument("--admin-user-id", default="smoke_admin")
    parser.add_argument("--hiring-specialist-user-id", default="smoke_hiring_specialist")
    parser.add_argument("--max-polls", type=int, default=40)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--template-id", default=DATA_ANALYST_TEMPLATE_ID)
    parser.add_argument("--run-id", default=None)
    add_remote_gate_auth_arguments(parser)
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    auth = resolve_remote_gate_auth(args)
    selection = _select_smoke_steps(auth)
    report = SmokeRunReport.start(selection)

    base_url = args.base_url.rstrip("/")
    template_id = str(args.template_id).strip() or DATA_ANALYST_TEMPLATE_ID
    smoke_run_id = str(args.run_id).strip() if args.run_id is not None else uuid4().hex
    if not smoke_run_id:
        raise RuntimeError("run_id must not be empty")

    report.record_run("health")
    _require_ok(requests.get(f"{base_url}/health", timeout=10), step="health", expected_status=200)
    report.record_run("meta_version")
    _require_ok(requests.get(f"{base_url}/v1/meta/version", timeout=10), step="meta_version", expected_status=200)

    if auth.mode == "bootstrap":
        report.record_run("issue_admin_token")
        admin_token = _issue_token(
            base_url=base_url,
            bootstrap_token=args.bootstrap_token,
            role="admin",
            tenant_id=args.tenant_id,
            user_id=args.admin_user_id,
        )
        report.record_run("issue_hiring_specialist_token")
        reviewer_token = _issue_token(
            base_url=base_url,
            bootstrap_token=args.bootstrap_token,
            role="hiring_specialist",
            tenant_id=args.tenant_id,
            user_id=args.hiring_specialist_user_id,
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
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    reviewer_headers = {"Authorization": f"Bearer {reviewer_token}"}

    report.record_run("list_assessment_templates")
    template_catalog = _require_ok(
        requests.get(f"{base_url}/v1/assessment-templates", headers=admin_headers, timeout=10),
        step="list_assessment_templates",
        expected_status=200,
    )
    template_ids = {str(item["id"]) for item in template_catalog.get("templates", [])}
    if template_id not in template_ids:
        raise RuntimeError(f"template catalog missing {template_id}")

    report.record_run("get_assessment_template")
    template_detail = _require_ok(
        requests.get(f"{base_url}/v1/assessment-templates/{template_id}", headers=admin_headers, timeout=10),
        step="get_assessment_template",
        expected_status=200,
    )
    seed_case = template_detail.get("seed_case")
    if not isinstance(seed_case, dict):
        raise RuntimeError("assessment template detail missing seed_case")
    report.record_run("validate_assessment_harness")
    harness_result = _require_ok(
        requests.post(
            f"{base_url}/v1/assessment-templates/{template_id}/harness/validate",
            headers=admin_headers,
            json=seed_case,
            timeout=10,
        ),
        step="validate_assessment_harness",
        expected_status=200,
    )
    if harness_result.get("status") != "passed":
        raise RuntimeError(f"canonical assessment harness failed: {harness_result}")

    report.record_run("create_case")
    case_payload = _require_ok(
        requests.post(
            f"{base_url}/v1/cases",
            headers=admin_headers,
            json={
                "title": "Staging Data Analyst Retention Smoke Case",
                "scenario": "Investigate a 30-day retention drop and produce an evidence-backed executive memo.",
                "simulator_block_ids": ["analysis_core"],
                "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
                "artifacts": [{"type": "csv", "name": "retention_events.csv"}],
                "metrics": [
                    {
                        "key": "time_to_first_action_ms",
                        "description": "Candidate starts analysis promptly.",
                        "formula": "first action event latency",
                        "source_events": ["session_started", "first_action"],
                    }
                ],
            },
            timeout=10,
        ),
        step="create_case",
        expected_status=201,
    )
    case_id = str(case_payload["id"])

    report.record_run("validate_case_blueprint")
    _require_ok(
        requests.post(
            f"{base_url}/v1/cases/{case_id}/validate",
            headers=admin_headers,
            timeout=10,
        ),
        step="validate_case_blueprint",
        expected_status=200,
    )

    report.record_run("submit_generate_job")
    generate_submit = _require_ok(
        requests.post(
            f"{base_url}/v1/cases/{case_id}/generate",
            headers={**admin_headers, "Idempotency-Key": f"staging-smoke-{smoke_run_id}-generate"},
            json={"mode": "fixture", "template_id": template_id, "variant_count": 12},
            timeout=10,
        ),
        step="submit_generate_job",
        expected_status=202,
    )
    report.record_run("generate_job")
    generate_result = _poll_job(
        base_url,
        admin_token,
        str(generate_submit["job_id"]),
        max_polls=args.max_polls,
        interval_seconds=args.poll_interval,
    )
    if str(generate_result.get("status")) != "completed":
        raise RuntimeError("generate job did not complete successfully")

    task_family_id = str(generate_result["result"]["task_family"]["id"])

    report.record_run("review_task_family")
    _require_ok(
        requests.post(
            f"{base_url}/v1/task-families/{task_family_id}/review",
            headers=reviewer_headers,
            json={"decision": "approve", "review_note": "smoke approve"},
            timeout=10,
        ),
        step="review_task_family",
        expected_status=200,
    )
    report.record_run("publish_refused")
    # Publication refuses a family without a scoring unit before it reads the binding. Only a scenario bundle
    # import or push stores a unit, so a case-generated family has none (scoring_unit_required).
    # TODO(L538 rubric-in-bundle step): publish a family imported from a bundle with its unit, then restore
    # the session, assistant and submit steps.
    refused = requests.post(
        f"{base_url}/v1/task-families/{task_family_id}/publish",
        headers=admin_headers,
        json=_publish_payload(),
        timeout=10,
    )
    if refused.status_code != 409 or refused.json().get("detail") != "scoring_unit_required":
        raise RuntimeError(f"publish_refused failed: status={refused.status_code} body={refused.text[:500]}")
    print(f"staging smoke: result task_family_id={task_family_id}")

    report.record_run("submit_redteam_job")
    redteam_submit = _require_ok(
        requests.post(
            f"{base_url}/v1/redteam/runs",
            headers={**admin_headers, "Idempotency-Key": f"staging-smoke-{smoke_run_id}-redteam"},
            json={"target_type": "case", "target_id": case_id},
            timeout=10,
        ),
        step="submit_redteam_job",
        expected_status=202,
    )
    report.record_run("redteam_job")
    redteam_result = _poll_job(
        base_url,
        admin_token,
        str(redteam_submit["job_id"]),
        max_polls=args.max_polls,
        interval_seconds=args.poll_interval,
    )
    if str(redteam_result.get("status")) != "completed":
        raise RuntimeError("redteam job did not complete successfully")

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
    _require_ok(
        requests.get(
            f"{base_url}/v1/audit-logs/verify",
            headers=admin_headers,
            timeout=10,
        ),
        step="verify_audit_logs",
        expected_status=200,
    )
    report.record_run("slo_probes")
    _require_ok(
        requests.get(
            f"{base_url}/v1/slo/probes",
            headers=admin_headers,
            timeout=10,
        ),
        step="slo_probes",
        expected_status=200,
    )
    report.record_run("workers_health")
    _require_ok(
        requests.get(
            f"{base_url}/v1/workers/health",
            headers=admin_headers,
            timeout=10,
        ),
        step="workers_health",
        expected_status=200,
    )
    report.record_run("jobs_stale_leases")
    _require_ok(
        requests.get(
            f"{base_url}/v1/jobs/stale-leases",
            headers=admin_headers,
            timeout=10,
        ),
        step="jobs_stale_leases",
        expected_status=200,
    )

    report.require_all_ran()
    verdict = "FULL PASS" if auth.mode == "bootstrap" else "SUBSET PASS"
    print(f"staging smoke: {verdict} mode={selection.mode}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"staging smoke: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
