"""Schema-only replay diagnostics; never inspect exception messages or row values."""

import re
from datetime import datetime

from .adapters.assistant_models import RECORDS, models_by_name
from .errors import LabError

RECORD_MODELS = {"sessions": "SessionModel", **RECORDS, "llm_calls": "LLMCallRecordModel"}


def model_detail(model, *, column=None):
    detail = {
        "record_class": next((name for name, cls in RECORD_MODELS.items() if cls == model.__name__), model.__name__),
        "table": model.__table__.name,
    }
    if column:
        detail["column"] = column
    return detail


def unavailable(code, record=None, column=None):
    detail = model_detail(models_by_name()[RECORD_MODELS[record]], column=column) if record else None
    raise LabError(code, status="unavailable", detail=detail)


def require_fields(model, row, *, code="assistant_state_field_unavailable"):
    from sqlalchemy import DateTime, JSON

    # Columns derived from frozen evidence stay out of exports; restore rebuilds them.
    for column in (column for column in model.__table__.columns if column.info.get("export", True)):
        if column.name not in row:
            raise LabError(code, status="unavailable", detail=model_detail(model, column=column.name))
        if isinstance(column.type, DateTime) and row[column.name] is not None:
            value = row[column.name]
            try:
                parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
                if not isinstance(parsed, datetime) or parsed.tzinfo is None:
                    raise ValueError
            except ValueError, TypeError:
                raise LabError(
                    "assistant_state_unavailable", status="unavailable", detail=model_detail(model, column=column.name)
                ) from None
        if row[column.name] is None and not column.nullable and not (
            isinstance(column.type, JSON) and not column.type.none_as_null
        ):
            raise LabError(
                "assistant_state_null_unavailable", status="unavailable", detail=model_detail(model, column=column.name)
            )


def database_error_detail(error):
    diag = getattr(error.orig, "diag", None)
    model = next(
        (model for model in models_by_name().values() if model.__table__.name == getattr(diag, "table_name", None)),
        None,
    )
    if model is None:
        return {}
    table = model.__table__
    detail = model_detail(model)
    column = getattr(diag, "column_name", None)
    if isinstance(column, str) and column in table.columns:
        detail["column"] = column
    name = getattr(diag, "constraint_name", None)
    constraint = next((item for item in (*table.constraints, *table.indexes) if item.name == name and name), None)
    if name == f"{table.name}_pkey":
        constraint = table.primary_key
    if constraint is not None:
        detail["constraint"] = name
        columns = [column.name for column in constraint.columns]
        if not columns and hasattr(constraint, "sqltext"):
            tokens = set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", str(constraint.sqltext)))
            columns = [column.name for column in table.columns if column.name in tokens]
        if columns:
            detail["column"] = ".".join(columns)
    return detail
