"""Data-plane routing governance gate.

Tenant-owned operational code must use ``app.db.router`` so tenants on the
``isolated_data`` tier reach their per-tenant database. Direct
``SessionLocal()`` use is allowed only for global-shared registries,
analytics aggregates, health probes, or migration source reads listed in
``ALLOWED_SHARED_SESSIONLOCAL``.
"""

from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = ROOT / "app"


ALLOWED_SHARED_SESSIONLOCAL: dict[str, str] = {
    "app/services/scenario_adopt.py": "library registry lookup and shared/local-dedicated adoption; isolated_data is refused before tenant reads",
    "app/services/tryout.py": "GLOBAL_SHARED organization/library registry lookup; tenant operations use shared_portal_session",
    "app/api/v1/endpoints/analytics.py": "GLOBAL_SHARED analytics aggregates",
    "app/api/v1/endpoints/org_portal.py": "GLOBAL_SHARED organization registry projections; this file also holds routed tenant sessions",
    "app/api/v1/endpoints/scenario_library_authoring.py": "GLOBAL_SHARED library organization registry lookup",
    "app/api/v1/endpoints/tenant.py": "GLOBAL_SHARED exact organization host lookup",
    "app/core/security.py": "IDENTITY active membership lookup for staff token issuance",
    "app/core/staff_identity.py": "IDENTITY staff claims and synthetic-staging token verification",
    "app/core/operator_api_keys.py": "GLOBAL_SHARED operator API keys: exact-digest lookup, use stamp and key management",
    "app/db/tenant_config.py": "shared tenant isolation-tier registry lookup",
    "app/db/analytics_outbox.py": "GLOBAL_SHARED analytics outbox aggregates",
    "app/services/assessment_autorevoke.py": "GLOBAL_SHARED organization ids for the hourly autorevoke; each tenant sweep uses a routed session",
    "app/services/session_timebox_sweep.py": "GLOBAL_SHARED organization ids for the timebox sweep; each tenant sweep uses a routed session",
    "app/services/dev_org_cleanup.py": "dev-only shared organization cleanup and canonical demo-org repair",
    "app/services/email_deliveries.py": "shared identity-plane org-invite token validation",
    "app/services/evaluator_conformance_artifacts.py": "shared evaluator artifact scan across score/report rows",
    "app/services/job_dispatch.py": "GLOBAL_SHARED job_dispatch_summary",
    "app/db/llm_call_records.py": "GLOBAL_SHARED LLM accounting rejection ledger",
    "app/services/org_directory.py": "shared identity-plane org-invite token rotation",
    "app/services/org_invite_revoke.py": "shared identity-plane org-invite revoke (IDENTITY org_invites; moved from org_directory.py)",
    "app/repositories/org_study_completion.py": "GLOBAL_SHARED organization completion settings; isolated operational sessions still read the shared registry",
    "app/services/org_staff_list.py": "IDENTITY memberships and users remain in the shared plane; setup tokens use the routed session",
    "app/services/org_portal.py": "GLOBAL_SHARED registries and IDENTITY staff; shared-only writes check/lock tier in the same session; other tenant reads are routed",
    "app/db/platform_operator_audit.py": "GLOBAL_SHARED platform-operator audit ledger",
    "app/services/platform_operator_reads.py": "GLOBAL_SHARED organization metadata and IDENTITY staff counts; this file also holds routed tenant sessions",
    "app/services/resend_webhooks.py": "shared pre-tenant webhook lookup through the provider-message RLS policy",
    "app/services/scenarios.py": "GLOBAL_SHARED organization/scenario registries; this file also holds routed tenant sessions",
    "app/services/scenario_bundles.py": "GLOBAL_SHARED library and organization registry lookups; library writes use shared_portal_session",
    "app/services/slo.py": "shared database health probe",
    "app/services/sso/oidc.py": "shared pre-auth SSO state/config lookup with explicit tenant scope",
    "app/services/sso/provisioning.py": "IDENTITY global user row read before SSO token issuance; provisioning writes the user and membership rows",
    "app/services/staff_auth.py": "IDENTITY credentials, organization registry, exact-digest setup tokens; shared-only tenant work uses tier-guarded sessions",
    "app/services/synthetic_staff_bootstrap.py": "shared synthetic-staging staff identity and revocation lookup",
    "app/services/tenant_config.py": "shared tenant routing/config registry and public profile projection",
    "app/services/tenant_migration.py": "shared source read before isolated-data copy",
    "app/services/workers.py": "GLOBAL_SHARED worker heartbeat registry",
}


def _matches() -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text()
        if "SessionLocal()" not in text:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith(("#", '"""', "'''")):
                continue
            if "SessionLocal()" in stripped:
                out.append((rel, lineno, stripped))
    return out


def main() -> int:
    failures: list[str] = []
    seen: set[str] = set()
    for rel, lineno, line in _matches():
        if rel in ALLOWED_SHARED_SESSIONLOCAL:
            seen.add(rel)
            continue
        failures.append(f"{rel}:{lineno}: direct SessionLocal() is not allowlisted: {line}")

    stale = sorted(set(ALLOWED_SHARED_SESSIONLOCAL) - seen)
    if stale:
        failures.extend(
            f"{rel}: allowlist entry is stale; no SessionLocal() call found" for rel in stale
        )

    print("Data-plane routing report:")
    print(f"  allowlisted shared SessionLocal files: {len(seen)}")
    if failures:
        print("\nFAILURES:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
