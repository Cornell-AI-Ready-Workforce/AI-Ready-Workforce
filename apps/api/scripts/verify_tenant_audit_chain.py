#!/usr/bin/env python
"""Phase 2A.7 — verify a tenant's audit-log hash chain end-to-end.

Walks ``audit_logs`` for a single tenant by hash links from ``GENESIS`` and
asserts:

* The first entry's ``prev_hash`` is ``GENESIS``.
* Each subsequent entry's ``prev_hash`` equals the prior entry's
  ``entry_hash`` (per-tenant linkage from Phase 1.12).
* The recomputed hash for every row matches the stored ``entry_hash``
  (using the existing ``compute_audit_entry_hash`` helper).
* No foreign-tenant entries are interleaved into this tenant's stream
  (defensive — Phase 1.12 made the chain tenant-local, but the read
  side should also confirm no cross-tenant rows leak through).

Usage::

    uv run python apps/api/scripts/verify_tenant_audit_chain.py \\
        --tenant-id <tenant>

Exit codes:
  0 — chain verifies clean
  1 — verification failure (details printed)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.audit_drill import verify_tenant_chain


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    args = parser.parse_args()

    ok, findings = verify_tenant_chain(args.tenant_id)
    if ok:
        print(f"OK: tenant {args.tenant_id!r} audit chain verified clean")
        return 0
    print(f"FAILURES for tenant {args.tenant_id!r}:")
    for line in findings:
        print(f"  - {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
