"""Phase 2A.7 — tenant export drill (importable form).

The CLI thin shim lives in ``apps/api/scripts/export_tenant_data.py``;
this module holds the enumeration logic so it's testable without a
subprocess.
"""

from __future__ import annotations

from sqlalchemy import and_, func, or_, select

from app.core.principal_context import PrincipalContext, with_principal
from app.db.base import Base
from app.db.router import get_session_for_tenant
from app.models import entities as _entities  # noqa: F401  (force registration)
from app.models.instruments import RubricModel, TaskFamilyModel
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind, tenant_owner_column


def tenant_row_filter(db, model: type, tenant_id: str):
    owned = tenant_owner_column(model) == tenant_id
    if model is not RubricModel:
        return owned
    # Historical NULL-owner rubrics belong in a tenant's copy only when its
    # families reference them, including distinct attempt rubrics.
    referenced = set()
    for rubric_id, flow in db.execute(select(TaskFamilyModel.rubric_id, TaskFamilyModel.flow_config).where(
        TaskFamilyModel.tenant_id == tenant_id,
    )):
        referenced.add(rubric_id)
        referenced.update(attempt["rubric_id"] for attempt in flow.get("attempts", []) if attempt.get("rubric_id"))
    return or_(owned, and_(RubricModel.owner_tenant_id.is_(None), RubricModel.id.in_(referenced)))


def export_tenant(tenant_id: str, *, limit: int = 50) -> dict:
    """Return per-table row counts (and sample IDs) for a tenant.

    Sets the principal context so RLS-protected queries succeed for the
    given tenant; the runtime role's principal-driven view is exactly
    what an isolated-data Tier-2 migration would carry forward.
    """
    if not tenant_id:
        raise ValueError("tenant_id must be a non-empty string")

    by_class = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    out: dict[str, dict] = {}

    principal = PrincipalContext(
        tenant_id=tenant_id, user_id="export_drill", actor_type="staff", roles=("admin",)
    )
    with with_principal(principal):
        with get_session_for_tenant(tenant_id) as db:
            for cls_name, kind in MODEL_TENANCY.items():
                if kind is not TenancyKind.TENANT_OWNED:
                    continue
                model = by_class.get(cls_name)
                if model is None:
                    continue
                pk_columns = list(model.__table__.primary_key.columns)
                tenant_filter = tenant_row_filter(db, model, tenant_id)
                count = db.execute(
                    select(func.count()).select_from(model).where(tenant_filter)
                ).scalar_one()
                if len(pk_columns) == 1:
                    pk_col = pk_columns[0]
                    sample = [
                        str(row[0])
                        for row in db.execute(select(pk_col).where(tenant_filter).limit(limit)).all()
                    ]
                else:
                    sample = []
                out[model.__tablename__] = {
                    "count": int(count),
                    "sample_ids": sample,
                }

    return {"tenant_id": tenant_id, "tables": out}
