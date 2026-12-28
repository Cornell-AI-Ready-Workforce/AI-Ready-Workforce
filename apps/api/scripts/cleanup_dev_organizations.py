#!/usr/bin/env python
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.core.dev_cleanup_target import require_local_cleanup_target
from app.core.owner_database_url import owner_database_url

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"


def load_local_runtime_env() -> Path | None:
    """Load the same local env file used by the dev/demo stack scripts."""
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


def main() -> int:
    load_local_runtime_env()
    parser = argparse.ArgumentParser(description="Prune local AI-Ready Workforce dev organizations.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply changes. Without this flag the command prints a dry-run plan.",
    )
    parser.add_argument(
        "--assert-clean",
        action="store_true",
        help="Fail if the dry-run shows any cleanup is needed. Intended for demo rehearsal gates.",
    )
    args = parser.parse_args()
    if args.assert_clean and args.apply:
        parser.error("--assert-clean cannot be combined with --apply")
    owner_url = (owner_database_url() or "").strip()
    try:
        require_local_cleanup_target(os.getenv("AIW_DATABASE_URL", ""), owner_url)
    except ValueError as exc:
        parser.error(str(exc))
    if args.apply:
        if not owner_url:
            parser.error("--apply requires AIW_DATABASE_OWNER_URL")
        os.environ["AIW_DATABASE_URL"] = owner_url

    from app.services.dev_org_cleanup import DevOrgCleanupError, cleanup_dev_organizations

    try:
        result = cleanup_dev_organizations(dry_run=not args.apply)
    except DevOrgCleanupError as exc:
        parser.error(str(exc))
    print(json.dumps(result.__dict__, indent=2, sort_keys=True))
    if args.assert_clean:
        needs_cleanup = (
            result.seeded_demo_org
            or bool(result.removed_slugs)
            or bool(result.removed_tenant_ids)
            or bool(result.removed_user_ids)
            or "aiw-demo" not in result.kept_slugs
        )
        if needs_cleanup:
            print(
                "dev organization cleanup check failed; run "
                "cleanup_dev_organizations.py --apply to keep AIW Demo and the scenario library",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
