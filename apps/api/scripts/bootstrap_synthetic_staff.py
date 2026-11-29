#!/usr/bin/env python
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.synthetic_staff_bootstrap import (
    SyntheticStaffBootstrapConfig,
    SyntheticStaffBootstrapError,
    bootstrap_synthetic_staff,
    reissue_synthetic_staff,
    revoke_synthetic_staff,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Issue, reissue, or revoke the guarded synthetic-staging staff handoff."
        )
    )
    parser.add_argument(
        "--action",
        choices=("issue", "reissue", "revoke"),
        default=os.environ.get("AIW_SYNTHETIC_STAFF_ACTION", "issue"),
    )
    args = parser.parse_args()

    try:
        config = SyntheticStaffBootstrapConfig.from_environ(os.environ)
        if args.action == "revoke":
            revoke_synthetic_staff(config)
            print(
                "synthetic-staff-bootstrap: REVOKED "
                f"tenant={config.tenant_id}"
            )
        else:
            issue = (
                reissue_synthetic_staff
                if args.action == "reissue"
                else bootstrap_synthetic_staff
            )
            result = issue(config)
            print(
                "synthetic-staff-bootstrap: ISSUED "
                f"tenant={result.tenant_id} user={result.user_id} "
                f"expires_at={result.expires_at.isoformat()} "
                "handoff=secretsmanager"
            )
    except SyntheticStaffBootstrapError as exc:
        print(f"synthetic-staff-bootstrap: FAIL ({exc})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
