#!/usr/bin/env python
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.schemas.fairness import FairnessSmokeRun
from app.services.fairness import FAIRNESS_SMOKE_CLAIM_BOUNDARY


def load_local_runtime_env() -> Path | None:
    """Load the same local env file used by dev/demo stack scripts."""
    for path in (API_DIR / ".env.local", API_DIR / ".env"):
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            os.environ.setdefault(key, value)
        return path
    return None


@dataclass(frozen=True)
class FairnessSmokeArtifactStatus:
    ok: bool
    reason: str
    run_id: str | None = None
    sample_size: int | None = None


def validate_fairness_smoke_artifact(
    run: FairnessSmokeRun | None,
    *,
    allow_empty: bool = False,
) -> FairnessSmokeArtifactStatus:
    if run is None:
        return FairnessSmokeArtifactStatus(False, "no_completed_fairness_smoke_run")
    if run.status != "completed":
        return FairnessSmokeArtifactStatus(False, "fairness_smoke_run_not_completed", str(run.id))

    summary = run.summary or {}
    evidence_refs = run.evidence_refs or {}
    sample_size = summary.get("sample_size")
    evidence_sample_size = evidence_refs.get("sample_size")
    if not isinstance(sample_size, int):
        return FairnessSmokeArtifactStatus(False, "summary_sample_size_missing", str(run.id))
    if evidence_sample_size != sample_size:
        return FairnessSmokeArtifactStatus(False, "evidence_sample_size_mismatch", str(run.id), sample_size)
    if sample_size <= 0 and not allow_empty:
        return FairnessSmokeArtifactStatus(False, "sample_size_zero", str(run.id), sample_size)

    if summary.get("fairness_claim_allowed") is not False:
        return FairnessSmokeArtifactStatus(False, "fairness_claim_boundary_missing", str(run.id), sample_size)
    claim_boundary = str(summary.get("claim_boundary") or "").strip()
    if claim_boundary != FAIRNESS_SMOKE_CLAIM_BOUNDARY:
        return FairnessSmokeArtifactStatus(False, "claim_boundary_text_missing", str(run.id), sample_size)

    cohort_readiness = summary.get("cohort_readiness")
    if not isinstance(cohort_readiness, dict):
        return FairnessSmokeArtifactStatus(False, "cohort_readiness_missing", str(run.id), sample_size)
    if not isinstance(cohort_readiness.get("minimum_sample_size"), int):
        return FairnessSmokeArtifactStatus(False, "minimum_sample_size_missing", str(run.id), sample_size)
    if not isinstance(cohort_readiness.get("meets_minimum"), bool):
        return FairnessSmokeArtifactStatus(False, "cohort_minimum_status_missing", str(run.id), sample_size)
    if not cohort_readiness.get("four_fifths_rule_status"):
        return FairnessSmokeArtifactStatus(False, "four_fifths_status_missing", str(run.id), sample_size)

    group_metrics = summary.get("group_metrics")
    if not isinstance(group_metrics, dict):
        return FairnessSmokeArtifactStatus(False, "group_metrics_missing", str(run.id), sample_size)
    overall_metrics = group_metrics.get("overall")
    if not isinstance(overall_metrics, dict):
        return FairnessSmokeArtifactStatus(False, "overall_group_metrics_missing", str(run.id), sample_size)
    if overall_metrics.get("sample_size") != sample_size:
        return FairnessSmokeArtifactStatus(False, "overall_sample_size_mismatch", str(run.id), sample_size)

    analyzed_session_ids = evidence_refs.get("analyzed_session_ids")
    if not isinstance(analyzed_session_ids, list):
        return FairnessSmokeArtifactStatus(False, "analyzed_session_ids_missing", str(run.id), sample_size)
    if len(analyzed_session_ids) != sample_size:
        return FairnessSmokeArtifactStatus(False, "analyzed_session_ids_count_mismatch", str(run.id), sample_size)

    return FairnessSmokeArtifactStatus(True, "fairness_smoke_artifact_valid", str(run.id), sample_size)


def latest_completed_run(tenant_id: str) -> FairnessSmokeRun | None:
    from app.core.principal_context import PrincipalContext, with_principal
    from app.services.fairness import list_fairness_smoke_runs_for_tenant

    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="production_pilot_gate",
        actor_type="worker",
        roles=("worker",),
    )
    with with_principal(principal):
        runs = list_fairness_smoke_runs_for_tenant(
            tenant_id,
            status="completed",
            limit=1,
        )
    return runs[0] if runs else None


def create_completed_run(tenant_id: str) -> FairnessSmokeRun:
    from app.core.principal_context import PrincipalContext, with_principal
    from app.schemas.fairness import FairnessSmokeRunCreate
    from app.services.fairness import create_fairness_smoke_run

    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="production_pilot_gate",
        actor_type="worker",
        roles=("worker",),
    )
    with with_principal(principal):
        return create_fairness_smoke_run(
            tenant_id,
            FairnessSmokeRunCreate(scope="tenant_recent", include_language_proxy=True),
            created_by="production_pilot_gate",
            request_id="production-pilot-gate",
        )


def _default_tenant_id() -> str:
    return os.getenv("AIW_DEDICATED_TENANT_ID") or os.getenv("AIW_DEV_ORGANIZATION_ID") or "org_aiw-demo"


def main() -> int:
    load_local_runtime_env()
    parser = argparse.ArgumentParser(description="Verify a completed fairness smoke artifact exists for pilot readiness.")
    parser.add_argument("--tenant-id", default=None)
    parser.add_argument(
        "--create-run",
        action="store_true",
        help="Create a tenant_recent fairness smoke run before validating the artifact.",
    )
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="Allow a completed smoke run with zero scored reports. Production pilot gate should not use this.",
    )
    args = parser.parse_args()

    tenant_id = args.tenant_id or _default_tenant_id()
    run = create_completed_run(tenant_id) if args.create_run else latest_completed_run(tenant_id)
    status = validate_fairness_smoke_artifact(run, allow_empty=args.allow_empty)
    if status.ok:
        print(
            "fairness-smoke-artifact: OK "
            f"tenant_id={tenant_id} run_id={status.run_id} sample_size={status.sample_size}"
        )
        return 0

    print(
        "fairness-smoke-artifact: FAIL "
        f"tenant_id={tenant_id} reason={status.reason} "
        f"run_id={status.run_id or 'n/a'} sample_size={status.sample_size if status.sample_size is not None else 'n/a'}",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
