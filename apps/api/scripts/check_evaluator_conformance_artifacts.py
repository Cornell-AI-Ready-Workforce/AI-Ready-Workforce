from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"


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


load_local_runtime_env()

from app.services.evaluator_conformance_artifacts import (
    EvaluatorConformanceScan,
    EvaluatorConformanceViolation,
    find_score_evaluator_conformance_violations,
    scan_score_evaluator_conformance_artifacts,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Fail if completed score rows or report payloads carry internal "
            "evaluator JSON diagnostics."
        )
    )
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--tenant-id", default=None)
    parser.add_argument(
        "--require-artifacts",
        action="store_true",
        help="Fail if the tenant-scoped scan sees no score rows or report payloads.",
    )
    return parser.parse_args()


def _default_tenant_id() -> str:
    return os.getenv("AIW_DEDICATED_TENANT_ID") or os.getenv("AIW_DEV_ORGANIZATION_ID") or "org_aiw-demo"


def main() -> int:
    load_local_runtime_env()
    args = parse_args()
    tenant_id = args.tenant_id or _default_tenant_id()
    scan = scan_score_evaluator_conformance_artifacts(limit=args.limit, tenant_id=tenant_id)
    if args.require_artifacts and scan.score_result_count == 0 and scan.report_count == 0:
        print(
            "evaluator-conformance-artifacts: FAIL "
            f"tenant_id={tenant_id} reason=no_visible_score_results",
            file=sys.stderr,
        )
        return 1
    if scan.violations:
        print("evaluator-conformance-artifacts: FAIL", file=sys.stderr)
        for violation in scan.violations:
            print(
                f"  artifact_type={violation.artifact_type} "
                f"  score_result_id={violation.score_result_id} "
                f"session_id={violation.session_id} reasons={','.join(violation.reasons)}",
                file=sys.stderr,
            )
        return 1
    print(
        f"evaluator-conformance-artifacts: OK tenant_id={tenant_id} "
        f"checked={scan.score_result_count} reports={scan.report_count}"
    )
    return 0


__all__ = [
    "EvaluatorConformanceScan",
    "EvaluatorConformanceViolation",
    "find_score_evaluator_conformance_violations",
    "scan_score_evaluator_conformance_artifacts",
]


if __name__ == "__main__":
    raise SystemExit(main())
