"""Restore a frozen workspace in the selected arm's scratch database."""

from copy import deepcopy
from importlib.util import find_spec
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from ..diagnostics import database_error_detail, model_detail, require_fields, unavailable
from ..errors import LabError
from .assistant_models import RECORDS, models_by_name
from .assistant_state import remap


def model_row(model, row, *, scaffold=False):
    from sqlalchemy import DateTime, inspect
    from datetime import datetime

    if not scaffold:
        require_fields(model, row, code="assistant_restore_field_unavailable")
    if model.__tablename__ == "sessions":
        from types import SimpleNamespace
        from app.repositories.session_instrument_write import frozen_instrument_values

        row = {**row, **frozen_instrument_values(SimpleNamespace(**row), None)}
    values = {}
    for field in inspect(model).column_attrs:
        column = field.columns[0]
        if column.name in row:
            value = row[column.name]
            if isinstance(column.type, DateTime) and isinstance(value, str):
                value = datetime.fromisoformat(value)
            values[field.key] = value
        elif not column.nullable and column.default is None and column.server_default is None:
            raise LabError(
                "assistant_restore_field_unavailable", status="unavailable",
                detail=model_detail(model, column=column.name),
            )
    return model(**values)


def restore_state(case, frozen, ctx):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.db.session import SessionLocal, settings
    from sqlalchemy.engine import make_url
    from scripts.prompt_lab.packets import pack_path

    models = models_by_name()
    if find_spec("app.content") is not None:
        from app.content.candidate_workspace_identity import tool_result_sha256
    else:
        from app.services.candidate_workspace_identity import tool_result_sha256

    url = ctx.scratch_database_url
    if (
        not url
        or settings.database_url != url
        or not make_url(url).database.startswith("aiw_lab_")
    ):
        raise LabError("scratch_database_not_configured")
    source = deepcopy(frozen)
    snapshot = source["session"]["instrument_snapshot"]
    override = pack_path(case, ctx)
    if override:
        from scripts.rescore_export import PackOverride

        snapshot = source["session"]["instrument_snapshot"] = PackOverride(override).apply(
            snapshot, snapshot["attempt"]["index"]
        )
    if snapshot.get("assistant_persona") != "generic_v3":
        unavailable("assistant_persona_unsupported", "sessions", "instrument_snapshot")
    ids = {source["session"][key]: str(uuid4()) for key in ("id", "tenant_id", "candidate_id", "task_family_id")}
    ids[snapshot["case"]["id"]] = str(uuid4())
    for name, class_name in RECORDS.items():
        for row in [
            *source[name],
            *([source["message"]] if name == "workspace_messages" else []),
            *([source["request_event"]] if name == "events" else []),
        ]:
            for column in models[class_name].__table__.primary_key:
                ids.setdefault(row[column.name], str(uuid4()))
    state = remap(source, ids)
    bound_ids = set(state["message"]["metadata"].get("context_item_ids", []))
    for row in state["workspace_context_items"]:
        if row["context_item_id"] in bound_ids:
            if row["removed_at"] or row["consumed_by_request_message_id"]:
                unavailable("assistant_context_unavailable", "workspace_context_items", "consumed_by_request_message_id.removed_at")
            row["consumed_by_request_message_id"] = state["message"]["message_id"]
    session = state["session"]
    tenant, candidate = session["tenant_id"], session["candidate_id"]
    principal = PrincipalContext(
        tenant_id=tenant, user_id=candidate, actor_type="candidate_session", roles=("candidate",)
    )
    snapshot = session["instrument_snapshot"]
    # Only the FK scaffold uses schema defaults; the turn reads the frozen instrument.
    family = dict(
        id=session["task_family_id"],
        tenant_id=tenant,
        case_id=snapshot["case"]["id"],
        rubric_id=snapshot["rubric"]["id"],
        variants=[snapshot["variant"]],
        status="published",
        version=snapshot["task_family"]["version"],
        flow_config=snapshot["flow_config"],
        generation_diagnostics=snapshot["generation_diagnostics"],
        scoring_config={},
        validity_review={},
        activated_at=snapshot["task_family"]["family_activated_at"],
    )
    try:
        with with_principal(principal), SessionLocal.begin() as db:
            db.add(models["OrganizationModel"](id=tenant, slug=tenant, name=tenant))
            db.add(models["TenantConfigModel"](tenant_id=tenant, ai_policy=ctx.runtime["tenant_policy"]))
            db.flush()
            db.add(model_row(models["CaseSpecModel"], {**snapshot["case"], "tenant_id": tenant}, scaffold=True))
            db.flush()
            db.add(model_row(models["TaskFamilyModel"], family, scaffold=True))
            db.flush()
            db.add(model_row(models["SessionModel"], session))
            db.flush()
            for name, class_name in RECORDS.items():
                rows = state[name]
                if name == "workspace_messages":
                    rows = [*rows, state["message"]]
                if name == "events":
                    rows = [*rows, state["request_event"]]
                if name == "artifact_revisions":
                    rows = sorted(rows, key=lambda row: row["revision_number"])
                for row in rows:
                    if name == "workspace_tool_invocations" and row["result"] is not None:
                        row["result_sha256"] = tool_result_sha256(row["result"])
                    db.add(model_row(models[class_name], row))
                    db.flush()
    except IntegrityError as error:
        reason = {
            "23502": "not_null", "23503": "foreign_key", "23505": "unique", "23514": "check",
        }.get(getattr(error.orig, "sqlstate", None), "integrity")
        raise LabError(
            f"assistant_restore_{reason}_violation", status="unavailable", detail=database_error_detail(error)
        ) from None
    return state, ids, principal
