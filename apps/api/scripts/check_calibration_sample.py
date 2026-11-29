#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"

if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from app.services.calibration_sample import (
    DEFAULT_MIN_RATERS_PER_SESSION,
    DEFAULT_MIN_SESSIONS,
    evaluate_calibration_sample,
)
from app.core.principal_context import PrincipalContext, with_principal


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


def _default_tenant_id() -> str:
    return os.getenv("AIW_DEDICATED_TENANT_ID") or os.getenv("AIW_DEV_ORGANIZATION_ID") or "org_aiw-demo"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Verify the assessment calibration sample has enough scored sessions "
            "with distinct human raters before validation-adjacent claims."
        )
    )
    parser.add_argument("--tenant-id", default=None)
    parser.add_argument(
        "--task-family-id",
        type=UUID,
        default=(
            UUID(os.environ["AIW_ASSESSMENT_CALIBRATION_TASK_FAMILY_ID"])
            if os.getenv("AIW_ASSESSMENT_CALIBRATION_TASK_FAMILY_ID")
            else None
        ),
        help="Optionally restrict the sample to one task family.",
    )
    parser.add_argument("--min-sessions", type=int, default=DEFAULT_MIN_SESSIONS)
    parser.add_argument("--min-raters-per-session", type=int, default=DEFAULT_MIN_RATERS_PER_SESSION)
    parser.add_argument("--json", action="store_true", help="Print the full status payload as JSON.")
    return parser.parse_args()


def main() -> int:
    load_local_runtime_env()
    from app.repositories.store import store

    args = parse_args()
    tenant_id = args.tenant_id or _default_tenant_id()
    principal = PrincipalContext(
        tenant_id=tenant_id,
        user_id="calibration_sample_check",
        actor_type="staff",
        roles=("admin",),
    )
    with with_principal(principal):
        status = evaluate_calibration_sample(
            store,
            tenant_id=tenant_id,
            min_sessions=args.min_sessions,
            min_raters_per_session=args.min_raters_per_session,
            task_family_id=args.task_family_id,
        )
    if args.json:
        print(json.dumps(status.model_dump(), indent=2, sort_keys=True))
    else:
        stream = sys.stdout if status.ok else sys.stderr
        label = "OK" if status.ok else "FAIL"
        print(
            "assessment-calibration-sample: "
            f"{label} tenant_id={tenant_id} reason={status.reason} "
            f"task_family_id={status.task_family_id or 'all'} "
            f"ready_sessions={status.sessions_with_required_raters}/{status.min_sessions} "
            f"scored_sessions={status.scored_assessment_session_count} "
            f"unique_reviewers={status.unique_reviewer_count} "
            f"raters_per_session={status.min_raters_per_session} "
            f"remaining_scored_sessions={status.remaining_scored_assessment_sessions} "
            f"remaining_rater_assignments={status.remaining_rater_assignments} "
            f"next_action={status.next_action}",
            file=stream,
        )
        for item in status.incomplete_sessions:
            print(
                "  incomplete "
                f"session_id={item.session_id} reviewers={item.reviewer_count}/{status.min_raters_per_session}",
                file=stream,
            )
        for action in status.collection_actions:
            details = [
                f"kind={action.kind}",
                f"count={action.count}",
                f"route={action.route}",
            ]
            if action.session_id:
                details.append(f"session_id={action.session_id}")
            if action.reviewer_count is not None and action.required_reviewer_count is not None:
                details.append(f"reviewers={action.reviewer_count}/{action.required_reviewer_count}")
            if action.reviewer_ids:
                details.append(f"reviewer_ids={','.join(action.reviewer_ids)}")
            if action.assignment_hint:
                details.append(f"hint={json.dumps(action.assignment_hint)}")
            print(f"  action {' '.join(details)} label={json.dumps(action.label)}", file=stream)
    return 0 if status.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
