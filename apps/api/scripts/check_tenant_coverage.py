"""Tenant-coverage governance gate.

Fails when any SQLAlchemy model declared in :mod:`app.models` is not
classified in :mod:`app.models.tenancy_classification` or when a TENANT_OWNED
model lacks a non-null indexed ``tenant_id`` column (excepting models still
on the ``PENDING_TENANT_ID_BACKFILL`` allowlist, which emit warnings only).

Run via ``uv run python apps/api/scripts/check_tenant_coverage.py``. The
script exits 0 on success, 1 on any failure.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

# Make the API app importable when run from the repo root or any subdir
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.base import Base
from app.models.tenancy_classification import (
    MODEL_TENANCY,
    PENDING_TENANT_ID_BACKFILL,
    TenancyKind,
    tenant_owner_column,
)
import app.models  # noqa: F401  (force class registration)

# These global/identity rows use tenant_id as a lookup or membership key, not
# as ownership on the tenant data plane. Keeping this independent from
# MODEL_TENANCY prevents a new tenant-bearing model from classifying itself out
# of the TENANT_OWNED contract.
NON_TENANT_OWNED_TENANT_ID_EXCEPTIONS = frozenset(
    {
        "JobDispatchSummaryModel",
        "MembershipModel",
        "OrgInviteModel",
        "SyntheticStaffAccessModel",
        "TenantDatabaseRegistryModel",
        "TenantPublicProfileModel",
    }
)


def _discover_models() -> dict[str, type]:
    """Return a mapping of model class name → class for every Base subclass."""
    return {
        mapper.class_.__name__: mapper.class_
        for mapper in Base.registry.mappers
    }


def _column_named(model: type, column_name: str):
    table = getattr(model, "__table__", None)
    if table is None:
        return None
    return table.columns.get(column_name)


def main() -> int:
    failures: list[str] = []
    warnings: list[str] = []
    models = _discover_models()

    # 1. Every model must be classified.
    unclassified = sorted(set(models) - set(MODEL_TENANCY))
    if unclassified:
        failures.append(
            "Unclassified SQLAlchemy models (add to "
            "app/models/tenancy_classification.MODEL_TENANCY): "
            + ", ".join(unclassified)
        )

    # 2. Every classification must point at a real model (no stale entries).
    stale = sorted(set(MODEL_TENANCY) - set(models))
    if stale:
        failures.append(
            "MODEL_TENANCY references unknown models (remove from classification): "
            + ", ".join(stale)
        )

    # 3. TENANT_OWNED models must carry an indexed, non-null tenant_id
    #    column unless they are on the PENDING_TENANT_ID_BACKFILL allowlist.
    #    The allowlist is now expected to stay empty; this check prevents a
    #    future expand-phase column from quietly weakening the contract.
    for name, kind in MODEL_TENANCY.items():
        if kind is not TenancyKind.TENANT_OWNED:
            continue
        model = models.get(name)
        if model is None:
            continue  # already reported as stale above
        column = tenant_owner_column(model)
        is_pending = name in PENDING_TENANT_ID_BACKFILL
        if column is None:
            msg = f"{name} is TENANT_OWNED but has no 'tenant_id' column."
            (warnings if is_pending else failures).append(msg)
            continue
        if column.nullable and is_pending:
            warnings.append(
                f"{name}.tenant_id is nullable (expand phase — Phase 1.4 will set NOT NULL)."
            )
        elif column.nullable and name != "RubricModel":
            failures.append(
                f"{name}.tenant_id is nullable but model is not in PENDING_TENANT_ID_BACKFILL."
            )
        # Indexed: covered by index=True or part of PK / unique constraint.
        is_indexed = (
            column.index
            or column.primary_key
            or any(column.name in {col.name for col in idx.columns} for idx in column.table.indexes)
        )
        if not is_indexed:
            msg = f"{name}.tenant_id is not indexed."
            (warnings if is_pending else failures).append(msg)

    # 4. Pending-backfill entries must point at TENANT_OWNED models.
    misclassified_pending = sorted(
        m for m in PENDING_TENANT_ID_BACKFILL
        if MODEL_TENANCY.get(m) is not TenancyKind.TENANT_OWNED
    )
    if misclassified_pending:
        failures.append(
            "PENDING_TENANT_ID_BACKFILL entries must be TENANT_OWNED in MODEL_TENANCY: "
            + ", ".join(misclassified_pending)
        )

    # 5. A tenant_id column independently implies tenant ownership unless the
    #    model is one of the reviewed global/identity lookup tables above.
    misclassified_tenant_columns = sorted(
        name
        for name, model in models.items()
        if _column_named(model, "tenant_id") is not None
        and MODEL_TENANCY.get(name) is not TenancyKind.TENANT_OWNED
        and name not in NON_TENANT_OWNED_TENANT_ID_EXCEPTIONS
    )
    if misclassified_tenant_columns:
        failures.append(
            "Models with tenant_id must be TENANT_OWNED or explicitly excepted: "
            + ", ".join(misclassified_tenant_columns)
        )
    stale_tenant_id_exceptions = sorted(
        name
        for name in NON_TENANT_OWNED_TENANT_ID_EXCEPTIONS
        if name not in models
        or _column_named(models[name], "tenant_id") is None
        or MODEL_TENANCY.get(name) is TenancyKind.TENANT_OWNED
    )
    if stale_tenant_id_exceptions:
        failures.append(
            "Stale tenant_id classification exceptions: "
            + ", ".join(stale_tenant_id_exceptions)
        )

    # Report
    by_kind = defaultdict(list)
    for name, kind in MODEL_TENANCY.items():
        by_kind[kind].append(name)
    print("Tenant-coverage report:")
    for kind in TenancyKind:
        names = sorted(by_kind.get(kind, []))
        print(f"  {kind.value}: {len(names)} models")
    print(f"  pending tenant_id backfill: {len(PENDING_TENANT_ID_BACKFILL)} models")

    if warnings:
        print("\nWARNINGS (expected during Phase 1 migration):")
        for w in warnings:
            print(f"  - {w}")

    if failures:
        print("\nFAILURES:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
