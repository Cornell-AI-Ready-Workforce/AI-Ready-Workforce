"""Replay boundaries and diagnostics use synthetic records only."""

import json
from types import SimpleNamespace
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from test_prompt_lab_assistant import assistant_export as assistant_export, context
from prompt_lab_fixtures import save_export
from scripts.prompt_lab.adapters.assistant import ADAPTER
from scripts.prompt_lab.errors import LabError
from scripts.prompt_lab.worker import error_fields


def test_freeze_rewinds_submission_without_changing_export(assistant_export, tmp_path):
    case, records, _, _ = assistant_export
    session = records["sessions"][0]
    session.update(status="submitted", submit_source="legacy_submit")
    source = Path(case.input["export"])
    save_export(source, records)
    frozen = ADAPTER.freeze(case, context(tmp_path))
    assert frozen["session"]["status"] == "active"
    assert frozen["session"]["submit_source"] is None


@pytest.mark.parametrize("damage", ["missing", "null", "missing_class", "tool_boundary", "timestamp", "purged_revision"])
def test_unavailable_state_identifies_record_and_column(assistant_export, tmp_path, damage):
    case, records, artifact, _ = assistant_export
    if damage == "missing":
        del records["sessions"][0]["submit_source"]
        code, record, table, column = (
            "assistant_state_field_unavailable", "sessions", "sessions", "submit_source"
        )
    elif damage == "null":
        records["workspace_messages"][0]["body"] = None
        code, record, table, column = (
            "assistant_state_null_unavailable", "workspace_messages", "candidate_workspace_messages", "body"
        )
    elif damage == "timestamp":
        records["workspace_messages"][0]["created_at"] = "2026-01-01T00:00:00"
        code, record, table, column = (
            "assistant_state_unavailable", "workspace_messages", "candidate_workspace_messages", "created_at"
        )
    elif damage == "purged_revision":
        revision = next(
            row for row in records["artifact_revisions"] if row["revision_id"] == artifact["latest_revision_id"]
        )
        revision["content_purged_at"] = revision["created_at"]
        code, record, table, column = (
            "assistant_state_unavailable", "artifact_revisions", "candidate_workspace_artifact_revisions", "content_purged_at"
        )
    else:
        records["workspace_tool_invocations"][0]["completed_at"] = None
        code, record, table, column = (
            "assistant_tool_boundary_unavailable", "workspace_tool_invocations",
            "candidate_workspace_tool_invocations", "completed_at"
        )
    source = Path(case.input["export"])
    save_export(source, records)
    if damage == "missing_class":
        (source / "workspace_tool_invocations.jsonl").unlink()
        code, column = "assistant_state_unavailable", None
    with pytest.raises(LabError) as raised:
        ADAPTER.freeze(case, context(tmp_path))
    failure = error_fields(raised.value)
    assert failure["status"] == "unavailable"
    assert failure["failure_code"] == code
    assert failure["detail"]["record_class"] == record
    assert failure["detail"]["table"] == table
    if column:
        assert failure["detail"]["column"] == column


@pytest.mark.parametrize(
    "values,constraint,column",
    [
        ({"submit_source": "PRIVATE_SENTINEL"}, "ck_sessions_submit_source", "submit_source"),
        ({"status": None}, None, "status"),
        ({"task_family_id": "PRIVATE_SENTINEL"}, "fk_sessions_task_family_tenant", "tenant_id.task_family_id"),
    ],
)
def test_database_failure_keeps_only_schema_diagnostics(client, values, constraint, column):
    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from test_assistant_persona_v3 import _v3_session

    session = _v3_session()
    with pytest.raises(IntegrityError) as raised, SessionLocal.begin() as db:
        db.execute(update(SessionModel).where(SessionModel.id == str(session.id)).values(**values))
    failure = error_fields(raised.value)
    assert failure["status"] == "failed"
    assert failure["failure_code"] == "IntegrityError"
    assert failure["detail"] == {
        "record_class": "sessions", "table": "sessions", "column": column,
        **({"constraint": constraint} if constraint else {}),
    }
    assert "PRIVATE_SENTINEL" not in json.dumps(failure)


def test_database_diagnostics_reject_identifiers_outside_arm_schema():
    error = IntegrityError("PRIVATE_SENTINEL", {"status": "PRIVATE_SENTINEL"}, RuntimeError("PRIVATE_SENTINEL"))
    error.orig.diag = SimpleNamespace(
        table_name="PRIVATE_SENTINEL", column_name="PRIVATE_SENTINEL", constraint_name="PRIVATE_SENTINEL"
    )
    assert error_fields(error) == {"status": "failed", "failure_code": "IntegrityError"}


@pytest.mark.parametrize("damage", ["constraint", "missing_defaulted_field"])
def test_restore_reports_unavailable_without_filling_defaults(assistant_export, tmp_path, monkeypatch, damage):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import session as database
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase
    from scripts.prompt_lab.adapters.assistant_restore import restore_state

    case, _, _, _ = assistant_export
    ctx = context(tmp_path)
    frozen = ADAPTER.freeze(case, ctx)
    if damage == "constraint":
        frozen["session"]["submit_source"] = "PRIVATE_SENTINEL"
    else:
        del frozen["session"]["is_preview"]
    scratch = ScratchDatabase(tmp_path / "restore", "production")
    engine = create_engine(scratch.url)
    try:
        scratch.create()
        scratch.migrate(ctx.tree)
        ctx.scratch_database_url = scratch.url
        factory = sessionmaker(engine)
        database.register_principal_session_listener(factory)
        monkeypatch.setattr(database, "SessionLocal", factory)
        monkeypatch.setattr(database.settings, "database_url", scratch.url)
        with pytest.raises(LabError) as raised:
            restore_state(case, frozen, ctx)
        failure = error_fields(raised.value)
        assert failure["status"] == "unavailable"
        assert failure["failure_code"] == (
            "assistant_restore_check_violation" if damage == "constraint" else "assistant_restore_field_unavailable"
        )
        assert failure["detail"] == {
            "record_class": "sessions", "table": "sessions",
            "column": "submit_source" if damage == "constraint" else "is_preview",
            **({"constraint": "ck_sessions_submit_source"} if damage == "constraint" else {}),
        }
        assert "PRIVATE_SENTINEL" not in json.dumps(failure)
    finally:
        engine.dispose()
        scratch.drop()
