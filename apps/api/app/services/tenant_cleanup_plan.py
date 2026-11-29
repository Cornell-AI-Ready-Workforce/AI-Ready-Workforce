"""Non-destructive cleanup planning for isolated-data migrations.

The shared-row cleanup runbook must delete tenant-owned rows child-first after
an isolated/dedicated destination has been verified. This module derives that
order from the current SQLAlchemy metadata so the runbook does not depend on a
hand-maintained table list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.base import Base
from app.models import entities as _entities  # noqa: F401  (force registration)
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind, tenant_owner_column


CONTRACT_VERSION = "aiw.isolated_data.cleanup_plan.v1"


@dataclass(frozen=True)
class CleanupTablePlan:
    model_name: str
    table_name: str
    depends_on: tuple[str, ...]
    referenced_by: tuple[str, ...]
    delete_sql: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "table_name": self.table_name,
            "depends_on": list(self.depends_on),
            "referenced_by": list(self.referenced_by),
            "delete_sql": self.delete_sql,
        }


class TenantCleanupPlanError(RuntimeError):
    """Raised when a safe tenant cleanup plan cannot be derived."""


def build_tenant_cleanup_plan() -> dict[str, Any]:
    """Return a tenant-owned shared-row cleanup plan.

    The plan is intentionally non-executable: it returns ordered table names and
    tenant-scoped SQL text that an operator can copy into a reviewed migration
    ticket after satisfying the isolated-data cleanup preconditions.
    """

    models = _tenant_owned_models_by_table()
    dependencies = _tenant_owned_dependencies(models)
    order = _topological_delete_order(models, dependencies)
    referenced_by = _referenced_by(models, dependencies)

    table_plans = [
        CleanupTablePlan(
            model_name=models[table_name].__name__,
            table_name=table_name,
            depends_on=tuple(sorted(dependencies.get(table_name, set()))),
            referenced_by=tuple(sorted(referenced_by.get(table_name, set()))),
            delete_sql=f"DELETE FROM {table_name} WHERE {tenant_owner_column(models[table_name]).name} = :tenant_id;",
        ).as_dict()
        for table_name in order
    ]

    return {
        "contract": CONTRACT_VERSION,
        "execution_mode": "non_destructive_plan_only",
        "tenant_scope_parameter": "tenant_id",
        "table_count": len(order),
        "deletion_order": order,
        "tables": table_plans,
        "excluded_table_kinds": _excluded_table_kinds(models),
        "warnings": [
            "This plan does not execute deletes.",
            "Run only after destination verification, snapshot, approval, and rollback-window checks are complete.",
            "Do not delete GLOBAL_SHARED, IDENTITY, or JOIN_OR_DERIVED tables from this plan.",
        ],
    }


def render_cleanup_sql(plan: dict[str, Any]) -> str:
    """Render the non-destructive plan as rollback-default SQL text."""

    statements = [
        "-- AI-Ready Workforce isolated-data shared-row cleanup plan.",
        "-- Non-destructive rehearsal default: this script ends with ROLLBACK.",
        "-- In psql, set the tenant first: \\set tenant_id 'org_aiw-demo'",
        "BEGIN;",
        "SET LOCAL app.current_tenant_id = :'tenant_id';",
        "",
    ]
    for table in plan["tables"]:
        statements.append(
            table["delete_sql"].replace(":tenant_id", ":'tenant_id'")
        )
    statements.extend(
        [
            "",
            "-- Verify zero tenant-owned shared rows remain before replacing ROLLBACK with COMMIT.",
            "ROLLBACK;",
        ]
    )
    return "\n".join(statements) + "\n"


def _tenant_owned_models_by_table() -> dict[str, type]:
    by_class = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    models: dict[str, type] = {}
    for model_name, kind in MODEL_TENANCY.items():
        if kind is not TenancyKind.TENANT_OWNED:
            continue
        model = by_class.get(model_name)
        if model is None:
            continue
        table = getattr(model, "__table__", None)
        if table is None or tenant_owner_column(model) is None:
            continue
        models[table.name] = model
    return models


def _tenant_owned_dependencies(models: dict[str, type]) -> dict[str, set[str]]:
    tenant_tables = set(models)
    dependencies: dict[str, set[str]] = {table_name: set() for table_name in tenant_tables}
    for table_name, model in models.items():
        for foreign_key in model.__table__.foreign_keys:
            referred_table = foreign_key.column.table.name
            if referred_table in tenant_tables and referred_table != table_name:
                dependencies[table_name].add(referred_table)
    return dependencies


def _referenced_by(
    models: dict[str, type],
    dependencies: dict[str, set[str]],
) -> dict[str, set[str]]:
    referenced: dict[str, set[str]] = {table_name: set() for table_name in models}
    for child, parents in dependencies.items():
        for parent in parents:
            referenced[parent].add(child)
    return referenced


def _topological_delete_order(
    models: dict[str, type],
    dependencies: dict[str, set[str]],
) -> list[str]:
    incoming_count = {table_name: 0 for table_name in models}
    children_by_parent: dict[str, set[str]] = {table_name: set() for table_name in models}
    for child, parents in dependencies.items():
        for parent in parents:
            incoming_count[parent] += 1
            children_by_parent[child].add(parent)

    ready = sorted(table for table, count in incoming_count.items() if count == 0)
    order: list[str] = []
    while ready:
        table_name = ready.pop(0)
        order.append(table_name)
        for parent in sorted(children_by_parent[table_name]):
            incoming_count[parent] -= 1
            if incoming_count[parent] == 0:
                ready.append(parent)
        ready.sort()

    if len(order) != len(models):
        unresolved = sorted(set(models) - set(order))
        raise TenantCleanupPlanError(
            "Cannot derive acyclic tenant cleanup order for: " + ", ".join(unresolved)
        )
    return order


def _excluded_table_kinds(models: dict[str, type]) -> dict[str, list[str]]:
    included_model_names = {model.__name__ for model in models.values()}
    by_class = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    excluded: dict[str, list[str]] = {}
    for model_name, kind in MODEL_TENANCY.items():
        if model_name in included_model_names:
            continue
        model = by_class.get(model_name)
        if model is None:
            continue
        table = getattr(model, "__table__", None)
        if table is None:
            continue
        excluded.setdefault(kind.value, []).append(table.name)
    return {kind: sorted(tables) for kind, tables in sorted(excluded.items())}
