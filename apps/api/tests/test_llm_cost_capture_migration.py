from __future__ import annotations

from sqlalchemy import Numeric, inspect

from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind
from app.models import model_calls


def test_llm_cost_schema_preserves_forward_only_unknowns() -> None:
    table = inspect(model_calls.LLMCallRecordModel).local_table
    assert isinstance(table.c.cost_usd.type, Numeric)
    assert table.c.cost_usd.nullable is True
    assert table.c.cost_source.nullable is True
    assert table.c.priced_model_id.nullable is True
    assert table.c.pricing_catalog_version.nullable is True
    assert {
        constraint.name for constraint in table.constraints if constraint.name is not None
    } >= {"ck_llm_call_records_cost_usd_nonnegative", "ck_llm_call_records_cost_source"}

    rejection_model = getattr(model_calls, "LLMAccountingRejectionModel")
    rejection_table = inspect(rejection_model).local_table
    assert rejection_table.name == "llm_accounting_rejections"
    assert "tenant_id" not in rejection_table.c
    assert MODEL_TENANCY["LLMAccountingRejectionModel"] is TenancyKind.GLOBAL_SHARED

