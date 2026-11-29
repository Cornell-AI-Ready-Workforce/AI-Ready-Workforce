#!/usr/bin/env python
"""Run Alembic/schema upgrades for every registered isolated tenant DB.

This is the fleet counterpart to ``make migrate``. It reads the
``tenant_databases`` registry, filters to tenants whose runtime config is
``isolated_data``, and upgrades each destination database independently.

The command continues after a per-tenant failure so operators get a full
failure list in one run, then exits nonzero when any tenant failed.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.repositories.store import store
from app.repositories.tenant_config import get_tenant_config
from app.services.tenant_migration import _prepare_target_schema


def _redact_url(url: str) -> str:
    if "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    creds, host_path = rest.rsplit("@", 1)
    if ":" not in creds:
        return f"{scheme}://{creds}@{host_path}"
    user, _password = creds.split(":", 1)
    return f"{scheme}://{user}:***@{host_path}"


def _upgrade_tenant_schema(connection_url: str, *, tenant_id: str) -> None:
    _prepare_target_schema(connection_url, tenant_id=tenant_id)


def _registered_isolated_tenants(*, tenant_id: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    tenants: list[tuple[str, dict[str, Any]]] = []
    for key, row in sorted(store.tenant_databases.items(), key=lambda item: str(item[0])):
        registered_tenant_id = str(row.get("tenant_id") or key)
        if tenant_id is not None and registered_tenant_id != tenant_id:
            continue
        if get_tenant_config(registered_tenant_id).isolation_tier != "isolated_data":
            continue
        tenants.append((registered_tenant_id, row))
    return tenants


def migrate_all_isolated_tenants(*, tenant_id: str | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    for registered_tenant_id, row in _registered_isolated_tenants(tenant_id=tenant_id):
        connection_url = row.get("connection_url")
        if not isinstance(connection_url, str) or not connection_url.strip():
            results.append(
                {
                    "tenant_id": registered_tenant_id,
                    "status": "failed",
                    "error": f"ValueError: tenant {registered_tenant_id} has an empty connection_url",
                }
            )
            continue

        try:
            _upgrade_tenant_schema(connection_url, tenant_id=registered_tenant_id)
        except Exception as exc:  # pragma: no cover - exercised in tests via monkeypatch
            results.append(
                {
                    "tenant_id": registered_tenant_id,
                    "status": "failed",
                    "connection_url_redacted": _redact_url(connection_url),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue

        results.append(
            {
                "tenant_id": registered_tenant_id,
                "status": "migrated",
                "connection_url_redacted": _redact_url(connection_url),
            }
        )

    ok = all(item["status"] == "migrated" for item in results)
    return {
        "ok": ok,
        "tenant_count": len(results),
        "tenants": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tenant-id",
        default=None,
        help="Optional tenant id filter for a single isolated tenant registry row.",
    )
    args = parser.parse_args(argv)

    report = migrate_all_isolated_tenants(tenant_id=args.tenant_id)
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
