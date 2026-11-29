"""Cross-tenant FK governance gate.

Walks the SQLAlchemy schema and inspects every foreign-key constraint that
originates from a TENANT_OWNED table. Each FK must either:

* target a row on the ``GLOBAL_FK_TARGETS`` allowlist (organizations,
  users, etc.), or
* be tenant-composite — the FK includes ``tenant_id`` on both sides.

Phase 2A.8: ``--strict`` is the default. Composite tenant-aware FKs are
declared in the SQLAlchemy mapping (``__table_args__``) so the gate is the
single source of truth. ``--no-strict`` is a temporary escape that demotes
violations to warnings — kept around for migration windows; should never
be set in CI.

Data mode (``--check-data``): when ``AIW_DATABASE_URL`` is set, scans
parent/child rows for ``tenant_id`` mismatches that the schema check
can't see. Best run against Postgres; tolerated as informational on
SQLite.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.base import Base
from app.models import entities as _entities  # noqa: F401
from app.models.tenancy_classification import (
    MODEL_TENANCY,
    TenancyKind,
)


GLOBAL_FK_TARGETS: set[str] = {
    "organizations",
    "users",
    "memberships",
    "org_invites",
    "worker_heartbeats",
    "idempotency_cache",
    # Phase 2A.1c materialized public profile (GLOBAL_SHARED).
    "tenant_public_profiles",
    # Phase 2A.1b dispatch summary (GLOBAL_SHARED).
    "job_dispatch_summary",
}


REQUIRED_TENANT_COMPOSITE_FKS: list[dict[str, Any]] = [
    {
        "child_table": "generator_conversations",
        "child_cols": ["tenant_id", "business_context_pack_id"],
        "parent_table": "business_context_packs",
    },
    {
        "child_table": "sessions",
        "child_cols": ["tenant_id", "task_family_id"],
        "parent_table": "task_families",
    },
    {
        "child_table": "score_runs",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "human_reviews",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "review_queue",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "submission_reviews",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "calibration_scores",
        "child_cols": ["tenant_id", "cohort_id"],
        "parent_table": "calibration_cohorts",
    },
    {
        "child_table": "calibration_scores",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "calibration_scores",
        "child_cols": ["tenant_id", "review_id"],
        "parent_table": "submission_reviews",
    },
    {
        "child_table": "assistant_feedback",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "interpretation_views",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "context_injection_traces",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "memory_chunks",
        "child_cols": ["tenant_id", "memory_entry_id"],
        "parent_table": "memory_entries",
    },
    {
        "child_table": "session_memory_digests",
        "child_cols": ["tenant_id", "session_id"],
        "parent_table": "sessions",
    },
    {
        "child_table": "task_quality_signals",
        "child_cols": ["tenant_id", "task_family_id"],
        "parent_table": "task_families",
    },
    {
        "child_table": "email_deliveries",
        "child_cols": ["tenant_id", "assessment_participant_id"],
        "parent_table": "assessment_participants",
    },
    {
        "child_table": "email_deliveries",
        "child_cols": ["tenant_id", "job_id"],
        "parent_table": "job_runs",
    },
    {
        "child_table": "email_delivery_events",
        "child_cols": ["tenant_id", "delivery_id"],
        "parent_table": "email_deliveries",
    },
]


def _table_to_classification() -> dict[str, TenancyKind]:
    by_class: dict[str, TenancyKind] = MODEL_TENANCY
    out: dict[str, TenancyKind] = {}
    for mapper in Base.registry.mappers:
        cls_name = mapper.class_.__name__
        kind = by_class.get(cls_name)
        if kind is None:
            continue
        out[mapper.class_.__tablename__] = kind
    return out


def _fk_is_tenant_composite(fk_constraint) -> bool:
    """Return True iff the FK includes tenant_id on both sides."""
    cols = {col.name for col in fk_constraint.columns}
    return "tenant_id" in cols and any(
        el.column.name == "tenant_id" for el in fk_constraint.elements
    )


def _walk_foreign_keys() -> list[dict[str, Any]]:
    """Return one descriptor per FK declared on every SQLAlchemy table."""
    table_kind = _table_to_classification()
    out: list[dict[str, Any]] = []
    for mapper in Base.registry.mappers:
        table = mapper.class_.__table__
        for constraint in table.foreign_key_constraints:
            out.append(
                {
                    "child_table": table.name,
                    "parent_table": constraint.referred_table.name,
                    "child_cols": [col.name for col in constraint.columns],
                    "kind": table_kind.get(table.name),
                    "tenant_composite": _fk_is_tenant_composite(constraint),
                }
            )
    return out


def classify_fks(
    fks: list[dict[str, Any]],
    *,
    strict: bool,
    global_targets: set[str],
) -> tuple[list[str], list[str]]:
    """Pure-function classifier — used by the gate AND by tests.

    Returns ``(failures, warnings)``. Each FK on a TENANT_OWNED parent
    that is not on the global allowlist and is not tenant-composite is a
    violation. ``strict=True`` reports it as a failure; ``strict=False``
    demotes it to a warning.
    """
    failures: list[str] = []
    warnings: list[str] = []
    for fk in fks:
        if fk["kind"] is not TenancyKind.TENANT_OWNED:
            continue
        if fk["parent_table"] in global_targets:
            continue
        if fk["tenant_composite"]:
            continue
        msg = (
            f"FK on TENANT_OWNED table {fk['child_table']}({', '.join(fk['child_cols'])}) "
            f"-> {fk['parent_table']} is not tenant-composite and target is not "
            f"on the global allowlist"
        )
        (failures if strict else warnings).append(msg)
    return failures, warnings


def required_fk_failures(fks: list[dict[str, Any]]) -> list[str]:
    """Return missing required same-tenant relationship constraints."""
    present = {
        (
            fk["child_table"],
            tuple(fk["child_cols"]),
            fk["parent_table"],
        )
        for fk in fks
        if fk["tenant_composite"]
    }
    failures: list[str] = []
    for required in REQUIRED_TENANT_COMPOSITE_FKS:
        key = (
            required["child_table"],
            tuple(required["child_cols"]),
            required["parent_table"],
        )
        if key not in present:
            failures.append(
                "Missing required tenant-composite FK: "
                f"{required['child_table']}({', '.join(required['child_cols'])}) "
                f"-> {required['parent_table']}(tenant_id, id)"
            )
    return failures


def evaluate(*, strict: bool, check_data: bool = False) -> dict[str, Any]:
    """Run the gate and return a structured report."""
    table_kind = _table_to_classification()
    by_kind: dict[str, list[str]] = defaultdict(list)
    for tbl, kind in table_kind.items():
        by_kind[kind.value].append(tbl)

    fks = _walk_foreign_keys()
    failures, warnings = classify_fks(fks, strict=strict, global_targets=GLOBAL_FK_TARGETS)
    failures.extend(required_fk_failures(fks))

    if check_data:
        warnings.extend(_data_mismatch_scan())

    return {
        "table_counts": {kind: len(tbls) for kind, tbls in by_kind.items()},
        "fk_count": len(fks),
        "required_fk_count": len(REQUIRED_TENANT_COMPOSITE_FKS),
        "failures": failures,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-data",
        action="store_true",
        help="Run the data-mismatch scan against AIW_DATABASE_URL.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        default=True,
        help="(Default since 2A.8.) Treat FK violations as failures.",
    )
    parser.add_argument(
        "--no-strict",
        dest="strict",
        action="store_false",
        help="Demote FK violations to warnings (migration-window escape).",
    )
    args = parser.parse_args()

    report = evaluate(strict=args.strict, check_data=args.check_data)

    print("Cross-tenant FK report:")
    for kind, count in sorted(report["table_counts"].items()):
        print(f"  {kind}: {count} tables")
    print(f"  foreign keys total: {report['fk_count']}")
    print(f"  required tenant-composite foreign keys: {report['required_fk_count']}")

    if report["warnings"]:
        print("\nWARNINGS:")
        for w in report["warnings"]:
            print(f"  - {w}")
    if report["failures"]:
        print("\nFAILURES:")
        for f in report["failures"]:
            print(f"  - {f}")
        return 1
    print("\nOK")
    return 0


def _data_mismatch_scan() -> list[str]:
    """Run a small set of parent/child tenant_id consistency scans.

    Best-effort: requires AIW_DATABASE_URL to point at a live database
    that has real data. Run against Postgres in production environments.
    """
    findings: list[str] = []
    try:
        from sqlalchemy import text
        from app.db.session import engine
    except Exception as exc:  # pragma: no cover — environment dependent
        findings.append(f"data-mismatch scan skipped: {exc}")
        return findings

    pairs = [
        (
            "generator_conversations",
            "business_context_pack_id",
            "business_context_packs",
        ),
        ("event_logs", "session_id", "sessions"),
        ("score_results", "session_id", "sessions"),
        ("reports", "session_id", "sessions"),
        ("export_runs", "session_id", "sessions"),
        ("deliverables", "session_id", "sessions"),
        ("oral_responses", "session_id", "sessions"),
        ("task_families", "case_id", "case_specs"),
        ("case_datasets", "case_id", "case_specs"),
        ("job_attempts", "job_id", "job_runs"),
    ]
    with engine.connect() as conn:
        for child, fk_col, parent in pairs:
            try:
                result = conn.execute(
                    text(
                        f"SELECT COUNT(*) FROM {child} c "
                        f"JOIN {parent} p ON p.id = c.{fk_col} "
                        f"WHERE c.tenant_id IS NOT NULL "
                        f"  AND p.tenant_id IS NOT NULL "
                        f"  AND c.tenant_id <> p.tenant_id"
                    )
                ).scalar()
            except Exception as exc:
                findings.append(f"{child}<->{parent}: scan failed ({exc})")
                continue
            if result and result > 0:
                findings.append(
                    f"{child}<->{parent}: {result} row(s) with mismatched tenant_id"
                )
    return findings


if __name__ == "__main__":
    sys.exit(main())
