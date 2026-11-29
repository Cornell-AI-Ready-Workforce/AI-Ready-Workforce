"""Each tenant-owned table is read by the operator candidate-data.zip or excluded here with a reason."""

from __future__ import annotations

import json

from app.db.base import Base
from app.models import entities as _entities  # noqa: F401  (force registration)
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind


# Tenant-owned tables that `read_tenant_candidate_data` does not read today, with the reason.
CANDIDATE_EXPORT_EXCLUSIONS = {
    "admin_policies": "tenant retention settings; no candidate rows",
    "business_context_packs": "scenario authoring input; no candidate rows",
    "case_datasets": "scenario authoring content; no candidate rows",
    "case_specs": "scenario authoring content; no candidate rows",
    "employee_links": "batch and CSV row per uploaded employee; its email repeats assessment_participants.participant_email",
    "employee_upload_batches": "staff upload batch (file name, uploader, counts); no candidate rows",
    "generator_conversations": "scenario generator conversation of staff; no candidate rows",
    "generator_idempotency_ledger": "retry ledger of scenario generator calls; no candidate rows",
    "release_gate_snapshots": "tenant release gate status; no candidate rows",
    "rubrics": "scoring instrument content; no candidate rows",
    "scenario_assignments": "tenant scenario assignment settings; no candidate rows",
    "scenario_copies": "library provenance of a tenant scenario copy (assignment, versions); no candidate rows",
    "scenario_revisions": "append-only history of library scenario bundles; no candidate rows",
    "score_promotions": "private operator reversal copies; never include saved score history in candidate-data.zip",
    "source_packs": "scenario source materials; no candidate rows",
    "sso_state": "short-lived SSO handshake secrets (PKCE verifier, nonce); the export leaves out credentials",
    "staff_setup_tokens": "staff setup token hashes; the export leaves out tokens and staff records",
    "steps_judge_checkpoints": "private per-job judge retry cache with no text; serving, permanent failure and"
                               " retention delete it",
    "task_families": "scenario content; no candidate rows",
    "task_quality_signals": "per-family scenario quality metrics; no candidate rows",
    "tenant_configs": "tenant runtime configuration; no candidate rows",
}


def _tenant_owned_tables() -> set[str]:
    by_name = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    return {by_name[name].__tablename__ for name, kind in MODEL_TENANCY.items() if kind is TenancyKind.TENANT_OWNED}


def coverage_failures(tenant_tables: set[str], exported: set[str], excluded: dict[str, str]) -> list[str]:
    failures = [
        f"{table}: tenant-owned table with no candidate-data.zip decision. Read it in"
        " app/services/platform_operator_exports.py, or add it to CANDIDATE_EXPORT_EXCLUSIONS"
        " in tests/test_candidate_export_coverage.py with a one-line reason."
        for table in sorted(tenant_tables - exported - excluded.keys())
    ]
    failures += [f"{table}: excluded but candidate-data.zip reads it; remove its exclusion."
                 for table in sorted(excluded.keys() & exported)]
    failures += [f"{table}: excluded but not a tenant-owned table; remove its exclusion."
                 for table in sorted(excluded.keys() - tenant_tables)]
    return failures


def test_each_tenant_table_is_exported_or_excluded_with_a_reason(client) -> None:
    from app.services.platform_operator_exports import read_tenant_candidate_data

    manifest = json.loads(read_tenant_candidate_data("tenant_a")["manifest.json"])

    assert coverage_failures(_tenant_owned_tables(), set(manifest["tables"]), CANDIDATE_EXPORT_EXCLUSIONS) == []
    assert all(reason.strip() for reason in CANDIDATE_EXPORT_EXCLUSIONS.values())


def test_a_new_tenant_table_without_a_decision_names_the_table_and_both_choices() -> None:
    failures = coverage_failures({"sessions", "scratch_table"}, {"sessions"}, {})

    assert failures == [
        "scratch_table: tenant-owned table with no candidate-data.zip decision. Read it in"
        " app/services/platform_operator_exports.py, or add it to CANDIDATE_EXPORT_EXCLUSIONS"
        " in tests/test_candidate_export_coverage.py with a one-line reason."
    ]
