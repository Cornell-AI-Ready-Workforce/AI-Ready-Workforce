#!/usr/bin/env python
"""Phase 2A.7 — dump a single tenant's row counts under the runtime role.

Sets the PrincipalContext to ``--tenant-id`` and queries every
TENANT_OWNED table for its row count and sample primary keys. Output is
a JSON document grouped by table.

Run with ``AIW_DATABASE_URL`` pointing at the runtime role
(aiw_app). The principal context drives RLS so the dump captures
exactly what one tenant's data plane contains under the production
isolation boundary — the same shape an isolated-data Tier-2 migration
will produce.

Usage::

    uv run python apps/api/scripts/export_tenant_data.py \\
        --tenant-id <tenant> [--limit 50]

Exit codes:
  0 — completed (output on stdout)
  1 — error (e.g. tenant_id empty, principal not accepted)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.tenant_export import export_tenant


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    try:
        report = export_tenant(args.tenant_id, limit=args.limit)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
