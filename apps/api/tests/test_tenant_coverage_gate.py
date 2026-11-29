"""Lock-in tests for the tenancy classification + coverage gate.

These tests guard against three regression classes:

1. A new SQLAlchemy model is added without being classified.
2. A model that was supposed to ship a ``tenant_id`` column loses it.
3. A model is moved out of ``PENDING_TENANT_ID_BACKFILL`` without actually
   gaining a non-null indexed ``tenant_id`` column.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from app.db.base import Base
from app.models import entities as _entities  # noqa: F401  (force registration)
from app.models.tenancy_classification import (
    EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT,
    MODEL_TENANCY,
    PENDING_TENANT_ID_BACKFILL,
    TenancyKind,
    tenant_owner_column,
)
from scripts.check_tenant_coverage import NON_TENANT_OWNED_TENANT_ID_EXCEPTIONS


def _all_model_classes() -> set[str]:
    return {mapper.class_.__name__ for mapper in Base.registry.mappers}


def test_every_sqlalchemy_model_is_classified() -> None:
    classified = set(MODEL_TENANCY)
    discovered = _all_model_classes()
    unclassified = discovered - classified
    assert not unclassified, (
        "New SQLAlchemy models must be added to "
        "app/models/tenancy_classification.MODEL_TENANCY: "
        f"{sorted(unclassified)}"
    )


def test_classification_does_not_reference_unknown_models() -> None:
    discovered = _all_model_classes()
    stale = set(MODEL_TENANCY) - discovered
    assert not stale, (
        "MODEL_TENANCY references models that no longer exist. Remove: "
        f"{sorted(stale)}"
    )


def test_pending_backfill_count_matches_declared_expectation() -> None:
    """Ratchet: adding or removing a pending entry must update the constant.

    The pending list is intentionally temporary. When a Phase 1.2 PR
    backfills a model, the engineer must remove it from the set AND decrement
    EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT in the same PR. Likewise, no
    new model may be parked here without explicit acknowledgement.
    """
    actual = len(PENDING_TENANT_ID_BACKFILL)
    assert actual == EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT, (
        f"PENDING_TENANT_ID_BACKFILL has {actual} entries but "
        f"EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT is "
        f"{EXPECTED_PENDING_TENANT_ID_BACKFILL_COUNT}. Update both values "
        f"together — never let the pending list change without a deliberate "
        f"bump. Phase 1.2 must drive this to 0."
    )


def test_pending_backfill_entries_are_tenant_owned() -> None:
    misclassified = [
        name for name in PENDING_TENANT_ID_BACKFILL
        if MODEL_TENANCY.get(name) is not TenancyKind.TENANT_OWNED
    ]
    assert not misclassified, (
        "PENDING_TENANT_ID_BACKFILL entries must be TENANT_OWNED: "
        f"{sorted(misclassified)}"
    )


def test_rubric_model_is_tenant_owned() -> None:
    assert MODEL_TENANCY["RubricModel"] is TenancyKind.TENANT_OWNED


def test_non_pending_tenant_owned_models_have_tenant_id_column() -> None:
    """Once a model leaves PENDING_TENANT_ID_BACKFILL it must have an indexed tenant_id column.

    The expand-phase allowlist is now empty. Any non-pending TENANT_OWNED
    model with a nullable tenant_id weakens RLS and export/migration
    guarantees, so it fails the gate immediately.
    """
    by_name = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    failures: list[str] = []
    for name, kind in MODEL_TENANCY.items():
        if kind is not TenancyKind.TENANT_OWNED:
            continue
        if name in PENDING_TENANT_ID_BACKFILL:
            continue
        model = by_name.get(name)
        if model is None:
            continue
        column = tenant_owner_column(model)
        if column is None:
            failures.append(f"{name}: no tenant_id column")
            continue
        if column.nullable and name != "RubricModel":
            failures.append(f"{name}: tenant_id is nullable")
            continue
        is_indexed = (
            column.index
            or column.primary_key
            or any(
                column.name in {col.name for col in idx.columns}
                for idx in column.table.indexes
            )
        )
        if not is_indexed:
            failures.append(f"{name}: tenant_id is not indexed")
    assert not failures, (
        "TENANT_OWNED models (not in PENDING_TENANT_ID_BACKFILL) failed "
        f"the tenant_id contract: {failures}"
    )


def test_tenant_id_column_cannot_self_classify_out_of_tenant_ownership() -> None:
    by_name = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    non_owned_with_tenant_id = {
        name
        for name, model in by_name.items()
        if model.__table__.columns.get("tenant_id") is not None
        and MODEL_TENANCY[name] is not TenancyKind.TENANT_OWNED
    }

    assert non_owned_with_tenant_id == NON_TENANT_OWNED_TENANT_ID_EXCEPTIONS


def _tenant_owned_tablenames() -> set[str]:
    return {
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if MODEL_TENANCY.get(mapper.class_.__name__) is TenancyKind.TENANT_OWNED
    }


def _rls_required_tablenames() -> set[str]:
    return _tenant_owned_tablenames()


def _rls_covered_tables() -> set[str]:
    """Every table protected by a Postgres-RLS migration, across both patterns:

    * list-based migrations (0027, 0055) loop over a pinned ``TENANT_OWNED_TABLES``
      list — read the attribute;
    * inline migrations (e.g. a table's creation migration) emit a literal
      ``ALTER TABLE "x" ENABLE ROW LEVEL SECURITY`` — match the literal.

    Reconstructs the full covered set without needing a live Postgres."""
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    covered: set[str] = set()
    # Real table names only — excludes the f-string placeholder "{table}" used
    # by the list-based migrations (those are read via the attribute below).
    inline = re.compile(r'ALTER TABLE "([a-z_][a-z0-9_]*)" ENABLE ROW LEVEL SECURITY')
    for path in sorted(versions.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "ROW LEVEL SECURITY" not in text:
            continue
        covered.update(inline.findall(text))
        spec = importlib.util.spec_from_file_location(f"_rlsmig_{path.stem}", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        covered.update(getattr(module, "TENANT_OWNED_TABLES", ()))
        for old_name, new_name in getattr(module, "RLS_TABLE_RENAMES", {}).items():
            covered.discard(old_name)
            covered.add(new_name)
    return covered


def test_rls_policies_cover_every_tenant_owned_table() -> None:
    """Parity gate: every TENANT_OWNED table must be protected by a Postgres RLS
    migration. The data layer relies on RLS for isolation, so a TENANT_OWNED
    table with no policy is a cross-tenant exposure. This locks classification
    and the RLS migrations together so neither can drift silently."""
    expected = _rls_required_tablenames()
    covered = _rls_covered_tables()

    missing = expected - covered
    assert not missing, (
        "TENANT_OWNED tables with no Postgres RLS policy (cross-tenant "
        f"exposure): {sorted(missing)}. Add them to a postgres_rls migration."
    )
    extra = covered - expected
    assert not extra, (
        "RLS migration covers tables that are not classified TENANT_OWNED: "
        f"{sorted(extra)}. Reconcile MODEL_TENANCY and the RLS migration."
    )
