#!/usr/bin/env python
"""Phase 2A.6 — two-tenant CI smoke (API + optional HTML).

Runs against a live API base URL (and optional frontend base domain).
Bootstraps two orgs via the dev bootstrap API, sets distinct branding on
each, then asserts:

* **API layer (always run)** — GET /v1/tenant/public-profile with each
  tenant's staff token returns tenant-specific branding.
* **HTML layer (skipped when frontend not reachable)** — fetches
  ``http://{tenant_slug}.{frontend_base}/dashboard`` and asserts
  legacy organizations cannot open the retired console (404).

Exit code 0 on success, non-zero on any failure (after a clear summary).

Run it with ``make two-tenant-smoke``. Defaults target the ``make qa-stack``
API on :8881. The HTML layer runs only when ``--frontend-base-domain`` is
set (the QA stack app serves ``localhost:3024``) and is skipped when the
frontend is unreachable.

After the smoke attempt, the script calls the dev organization cleanup
endpoint as a dry run and reports which orgs a cleanup would remove. The
endpoint removes every org except AIW Demo and the scenario library, so pass ``--apply-cleanup`` only
on a stack that nobody else uses.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TenantSpec:
    slug: str
    name: str
    primary_color: str


_TENANT_A = TenantSpec(
    slug="tenant-smoke-a",
    name="Tenant Smoke Alpha",
    primary_color="#0071e3",
)
_TENANT_B = TenantSpec(
    slug="tenant-smoke-b",
    name="Tenant Smoke Beta",
    primary_color="#ff5733",
)


def _http(method: str, url: str, *, headers: dict[str, str] | None = None, body: dict | None = None) -> tuple[int, dict | str]:
    payload = None
    h = dict(headers or {})
    if body is not None:
        payload = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=payload, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read().decode()
            try:
                return resp.status, json.loads(data)
            except json.JSONDecodeError:
                return resp.status, data
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except urllib.error.URLError as e:
        return 0, str(e)


def _bootstrap_tenant(api: str, bootstrap_token: str, spec: TenantSpec) -> tuple[str, str]:
    """Bootstrap an org and return (tenant_id, admin access_token).

    Re-runnable: when an org with the slug already exists, look it up
    instead of re-bootstrapping.
    """
    tenant_id: str | None = None

    # Try to bootstrap. 409 = already exists; in that case fall through and
    # look up the tenant_id via the dev orgs listing.
    status, body = _http(
        "POST",
        f"{api}/v1/dev/bootstrap-org",
        headers={"X-Bootstrap-Token": bootstrap_token},
        body={
            "name": spec.name,
            "slug": spec.slug,
            "admin_email": f"admin@{spec.slug}.test",
            "hiring_manager_email": f"hm@{spec.slug}.test",
            "hiring_specialist_email": f"hs@{spec.slug}.test",
        },
    )
    if status in (200, 201) and isinstance(body, dict):
        org = body.get("organization") or {}
        tenant_id = str(org.get("organization_id") or org.get("id") or "")
    elif status == 409:
        pass  # already exists; resolve below
    else:
        raise RuntimeError(f"bootstrap failed for {spec.slug}: {status} {body!r}")

    if not tenant_id:
        # Look up the existing org by slug.
        status, body = _http(
            "GET",
            f"{api}/v1/dev/organizations",
            headers={"X-Bootstrap-Token": bootstrap_token},
        )
        if status != 200 or not isinstance(body, dict):
            raise RuntimeError(f"dev orgs lookup failed for {spec.slug}: {status} {body!r}")
        for item in body.get("items", []):
            org = item.get("organization") or {}
            if org.get("slug") == spec.slug:
                tenant_id = str(org.get("organization_id") or org.get("id") or "")
                break
        if not tenant_id:
            raise RuntimeError(f"could not resolve tenant_id for {spec.slug} after 409")

    # Issue an admin token under the bootstrap token's privilege.
    status, body = _http(
        "POST",
        f"{api}/v1/auth/token",
        headers={"X-Bootstrap-Token": bootstrap_token},
        body={"role": "admin", "user_id": f"smoke_admin_{spec.slug}", "tenant_id": tenant_id},
    )
    if status not in (200, 201):
        raise RuntimeError(f"admin token issue failed for {spec.slug}: {status} {body!r}")
    if not isinstance(body, dict):
        raise RuntimeError(f"admin token response not JSON: {body!r}")
    access_token = str(body.get("access_token") or "")
    if not access_token:
        raise RuntimeError(f"admin token response missing access_token: {body!r}")
    return tenant_id, access_token


def _set_branding(api: str, token: str, spec: TenantSpec) -> None:
    status, body = _http(
        "PUT",
        f"{api}/v1/admin/tenant/config",
        headers={"Authorization": f"Bearer {token}"},
        body={
            "branding": {
                "display_name": spec.name,
                "primary_color": spec.primary_color,
            },
        },
    )
    if status != 200:
        raise RuntimeError(f"branding PUT failed for {spec.slug}: {status} {body!r}")


def _api_assertions(api: str, spec: TenantSpec, token: str) -> list[str]:
    """Return a list of failure messages (empty list = all assertions pass)."""
    failures: list[str] = []

    # public profile
    status, body = _http(
        "GET",
        f"{api}/v1/tenant/public-profile",
        headers={"Authorization": f"Bearer {token}"},
    )
    if status != 200 or not isinstance(body, dict):
        failures.append(f"{spec.slug}: public-profile {status} {body!r}")
    else:
        if body.get("display_name") != spec.name:
            failures.append(
                f"{spec.slug}: public-profile display_name {body.get('display_name')!r} "
                f"!= {spec.name!r}"
            )

    return failures


def _frontend_assertions(frontend_base: str, spec: TenantSpec) -> list[str]:
    """Best-effort fetch from the rendered frontend; skip cleanly if unreachable."""
    if not frontend_base:
        return ["__skip__: frontend_base unset"]
    url = f"http://{spec.slug}.{frontend_base}/dashboard"
    status, body = _http("GET", url)
    if status == 0:
        return [f"__skip__: frontend unreachable at {url} ({body})"]
    if status != 404:
        return [f"{spec.slug}: retired console {url} returned {status}, expected 404"]
    return []


def _cleanup_dev_organizations(api: str, bootstrap_token: str, *, apply: bool) -> dict[str, Any]:
    status, body = _http(
        "POST",
        f"{api}/v1/dev/organizations/cleanup",
        headers={"X-Bootstrap-Token": bootstrap_token},
        body={"dry_run": not apply},
    )
    if status != 200 or not isinstance(body, dict):
        raise RuntimeError(f"cleanup failed: {status} {body!r}")
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--api-base-url",
        default=os.getenv("AIW_API_BASE_URL", "http://127.0.0.1:8881"),
    )
    parser.add_argument(
        "--bootstrap-token",
        default=os.getenv("AIW_BOOTSTRAP_TOKEN", "aiw-bootstrap-dev"),
    )
    parser.add_argument(
        "--frontend-base-domain",
        default=os.getenv("AIW_APP_BASE_DOMAIN", ""),
        help="e.g. 'localhost:3024'. Empty disables HTML assertions.",
    )
    parser.add_argument(
        "--apply-cleanup",
        action="store_true",
        help="Remove every org except AIW Demo and the scenario library after the smoke. The default is a dry run.",
    )
    args = parser.parse_args()

    print(f"two-tenant smoke against {args.api_base_url}")

    failures: list[str] = []
    skips: list[str] = []
    for spec in (_TENANT_A, _TENANT_B):
        try:
            tenant_id, token = _bootstrap_tenant(args.api_base_url, args.bootstrap_token, spec)
            _set_branding(args.api_base_url, token, spec)
            print(f"  bootstrapped {spec.slug} (tenant_id={tenant_id})")
            failures.extend(_api_assertions(args.api_base_url, spec, token))
            for line in _frontend_assertions(args.frontend_base_domain, spec):
                if line.startswith("__skip__"):
                    skips.append(f"  {spec.slug}: {line[len('__skip__: '):]}")
                else:
                    failures.append(line)
        except Exception as exc:
            failures.append(f"{spec.slug}: {type(exc).__name__}: {exc}")

    try:
        result = _cleanup_dev_organizations(
            args.api_base_url, args.bootstrap_token, apply=args.apply_cleanup
        )
        kept_slugs = ", ".join(result.get("kept_slugs") or [])
        removed_slugs = result.get("removed_slugs") or []
        removed_tenant_ids = result.get("removed_tenant_ids") or []
        if args.apply_cleanup:
            print(
                "  cleanup: "
                f"kept=[{kept_slugs}] removed_orgs={len(removed_slugs)} "
                f"removed_tenant_scopes={len(removed_tenant_ids)}"
            )
        else:
            print(
                "  cleanup dry run: "
                f"would remove orgs=[{', '.join(removed_slugs)}] kept=[{kept_slugs}]; "
                "pass --apply-cleanup to remove them"
            )
    except Exception as exc:
        failures.append(f"cleanup: {type(exc).__name__}: {exc}")

    if skips:
        print("\nskipped:")
        for s in skips:
            print(s)

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
