#!/usr/bin/env python
"""Phase 3 — bootstrap the single tenant on a dedicated deploy.

Reads ``AIW_DEDICATED_TENANT_ID``, ``AIW_DEDICATED_TENANT_SLUG``,
and ``AIW_DEDICATED_TENANT_DISPLAY_NAME`` from the environment (or
takes them as CLI flags) and idempotently seeds the organization +
tenant config with ``isolation_tier='dedicated'``.

Run once on first boot of a dedicated deploy::

    uv run python apps/api/scripts/bootstrap_dedicated_tenant.py

Or with explicit flags (e.g. for one-off ops fixes)::

    uv run python apps/api/scripts/bootstrap_dedicated_tenant.py \\
        --tenant-id acme_corp --slug acme --display-name "Acme Corp"

Exit codes:
  0 — completed (idempotent; safe to re-run)
  1 — error (missing env / invalid args)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.bootstrap_dedicated_tenant import (
    DedicatedTenantBootstrapError,
    bootstrap_dedicated_tenant,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tenant-id",
        default=os.environ.get("AIW_DEDICATED_TENANT_ID"),
    )
    parser.add_argument(
        "--slug", default=os.environ.get("AIW_DEDICATED_TENANT_SLUG")
    )
    parser.add_argument(
        "--display-name",
        default=os.environ.get("AIW_DEDICATED_TENANT_DISPLAY_NAME"),
    )
    args = parser.parse_args()

    missing: list[str] = []
    if not args.tenant_id:
        missing.append("--tenant-id / AIW_DEDICATED_TENANT_ID")
    if not args.slug:
        missing.append("--slug / AIW_DEDICATED_TENANT_SLUG")
    if not args.display_name:
        missing.append("--display-name / AIW_DEDICATED_TENANT_DISPLAY_NAME")
    if missing:
        print(
            f"ERROR: required values missing: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 1

    try:
        bootstrap_dedicated_tenant(
            tenant_id=args.tenant_id,
            slug=args.slug,
            display_name=args.display_name,
        )
    except DedicatedTenantBootstrapError as exc:
        print(f"ERROR: DedicatedTenantBootstrapError: {exc}", file=sys.stderr)
        return 1

    print(
        f"Bootstrapped tenant {args.tenant_id!r} (slug={args.slug!r}) "
        f"with isolation_tier=dedicated."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
