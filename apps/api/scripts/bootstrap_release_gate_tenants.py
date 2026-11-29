#!/usr/bin/env python
"""Provision the two shared tenants exercised by the hermetic release gate."""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import sys


API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.services.org_directory import ensure_organization


RELEASE_GATE_TENANTS = (
    ("tenant_ci", "tenant-ci", "Tenant CI"),
    ("tenant_ci_load", "tenant-ci-load", "Tenant CI Load"),
)


def main(*, environ: Mapping[str, str] | None = None) -> int:
    environment = environ if environ is not None else os.environ
    if environment.get("GITHUB_ACTIONS") != "true":
        print(
            "release-gate-tenant-bootstrap: ERROR requires GITHUB_ACTIONS=true",
            file=sys.stderr,
        )
        return 1
    for tenant_id, slug, name in RELEASE_GATE_TENANTS:
        ensure_organization(tenant_id, slug=slug, name=name)
    print(f"release-gate-tenant-bootstrap: OK tenants={len(RELEASE_GATE_TENANTS)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
