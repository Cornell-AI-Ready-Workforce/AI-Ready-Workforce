#!/usr/bin/env python
"""Phase 2B.5 follow-on — migrate a tenant from shared → isolated_data.

Copies every TENANT_OWNED row keyed on ``tenant_id == <tenant>`` from
the shared engine into a per-tenant destination database, registers the
destination URL in ``tenant_databases``, and flips
``tenant_config.isolation_tier`` to ``isolated_data``. Idempotent on
re-run; supports ``--dry-run`` to preview the row counts that would be
copied.

Stop candidate traffic and worker jobs for this tenant; drain in-flight work before the copy.
Keep candidate traffic and worker jobs stopped until this tool reports success. After the tier flip,
the tool waits for the 30-second tier-cache TTL plus five seconds. Re-runs also
wait, so an interrupted drain cannot be bypassed.

The shared engine's rows are intentionally NOT deleted. Verify the
destination first (``verify_tenant_audit_chain.py`` against the new
URL, plus a row-count diff) before running the documented cleanup step
in ``architecture/identity-and-tenancy.md``.

Usage::

    uv run python apps/api/scripts/migrate_tenant_to_isolated.py \\
        --tenant-id <tenant> \\
        --connection-url postgresql+psycopg://... \\
        [--admin-user-id admin_1] [--dry-run]

Exit codes:
  0 — completed (JSON report on stdout)
  1 — error (see stderr for details)
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.security import UserContext
from app.services.tenant_migration import (
    TenantMigrationError,
    migrate_tenant_to_isolated,
)


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("app.services.tenant_migration").setLevel(logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument(
        "--connection-url",
        required=True,
        help="Destination SQLAlchemy URL for the isolated tenant DB.",
    )
    parser.add_argument(
        "--admin-user-id",
        default="ops_migration",
        help="User id recorded on audit entries.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report row counts that would be copied; do not mutate.",
    )
    args = parser.parse_args()

    user = UserContext(
        user_id=args.admin_user_id,
        organization_id=args.tenant_id,
        role="admin",
        org_slug=args.tenant_id.replace("_", "-"),
    )

    try:
        report = migrate_tenant_to_isolated(
            user, connection_url=args.connection_url, dry_run=args.dry_run
        )
    except TenantMigrationError as exc:
        print(f"ERROR: TenantMigrationError: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover — surface any unexpected issue
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
