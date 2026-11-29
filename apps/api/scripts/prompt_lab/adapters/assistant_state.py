"""Scratch lifecycle and exported workspace restoration. No app imports at module load."""

from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
from importlib.util import module_from_spec, spec_from_file_location

from ..errors import LabError
from ..diagnostics import require_fields, unavailable
from ..packets import packet_scope
from .assistant_models import RECORDS, models_by_name


class ReplayError(ValueError):
    pass


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ReplayError("export timestamps require a timezone")
    return parsed


def artifacts_before(artifacts, revisions, cutoff):
    rebuilt = []
    for artifact in artifacts:
        if timestamp(artifact["created_at"]) >= cutoff:
            continue
        eligible = [row for row in revisions[artifact["artifact_id"]] if timestamp(row["created_at"]) < cutoff]
        if not eligible:
            unavailable("assistant_state_unavailable", "artifact_revisions", "created_at")
        latest = max(eligible, key=lambda row: row["revision_number"])
        if latest.get("content_purged_at"):
            unavailable("assistant_state_unavailable", "artifact_revisions", "content_purged_at")
        if "content" not in latest:
            unavailable("assistant_state_unavailable", "artifact_revisions", "content")
        rebuilt.append(
            {**deepcopy(artifact), "latest_revision_id": latest["revision_id"], "latest_revision": deepcopy(latest)}
        )
    return rebuilt


def conversation_items(events, messages):
    items, changes = [], {}
    for event in events:
        kind, payload = event["event_type"], event["payload"]
        if kind == "workspace_message_appended":
            message = messages[payload["message_id"]]
            for field in ("role", "seq"):
                if message[field] != payload[field]:
                    unavailable("assistant_state_unavailable", "workspace_messages", field)
            items.append({"kind": "message", "message": message})
        elif kind == "changeset_created":
            item = {"kind": "change_set", "changeset": deepcopy(payload)}
            changes[payload["changeset_id"]] = item
            items.append(item)
        elif kind.startswith("changeset_") and "status" in payload:
            changes[payload["changeset_id"]]["changeset"]["status"] = payload["status"]
        elif kind == "assistant_turn_completed" and "note" in payload:
            changes[payload["changeset_id"]]["note"] = payload["note"]
    return items


class ScratchDatabase:
    def __init__(self, run, arm):
        from sqlalchemy.engine import make_url

        if arm not in {"production", "proposed"}:
            raise LabError("scratch_arm_invalid")
        self.name = f"aiw_lab_{hashlib.sha256(str(Path(run).expanduser().resolve()).encode()).hexdigest()[:12]}_{arm}"
        self.role = self.name + "_app"
        self.artifacts_dir = Path(run).expanduser().resolve() / f"session-artifacts-{arm}"
        self.admin = make_url(
            os.environ.get("AIW_TEST_ADMIN_URL", "postgresql+psycopg://aiw:aiw@localhost:5433/aiw_demo")
        )
        if self.admin.get_backend_name() != "postgresql" or self.admin.host not in {"localhost", "127.0.0.1", "::1"}:
            raise LabError("scratch_local_postgres_required")
        self.owner_url = self.admin.set(database=self.name).render_as_string(hide_password=False)
        self.password = secrets.token_hex(24)
        self.url = self.admin.set(database=self.name, username=self.role, password=self.password).render_as_string(
            hide_password=False
        )

    def drop(self):
        from sqlalchemy import create_engine, text

        try:
            engine = create_engine(self.admin, isolation_level="AUTOCOMMIT")
            try:
                with engine.connect() as db:
                    db.execute(text(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)'))
                    db.execute(text(f'DROP ROLE IF EXISTS "{self.role}"'))
            finally:
                engine.dispose()
        finally:
            if self.artifacts_dir.exists():
                shutil.rmtree(self.artifacts_dir)

    def create(self):
        from sqlalchemy import create_engine, text

        self.drop()
        engine = create_engine(self.admin, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as db:
                db.execute(text(f'CREATE DATABASE "{self.name}"'))
        finally:
            engine.dispose()
        # Creation precedes arm selection; the shared private writer imports app code.
        self.artifacts_dir.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.artifacts_dir.mkdir(mode=0o700)

    def migrate(self, tree):
        from alembic import command
        from alembic.config import Config

        api = Path(tree) / "apps/api"
        config = Config(str(api / "alembic.ini"))
        config.set_main_option("script_location", str(api / "alembic"))
        config.attributes["database_url_override"] = self.owner_url
        command.upgrade(config, "head")
        # Role grants name schema objects, so they must come from the migrated arm.
        spec = spec_from_file_location("prompt_lab_arm_provision", api / "scripts/provision_runtime_role.py")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        module.provision_runtime_role(owner_url=self.owner_url, role_name=self.role, password=self.password)


def load_records(case, ctx):
    from scripts.rescore_export import read_rows

    with packet_scope(case, ctx) as (session, directories):
        records = {}
        for name in (*RECORDS, "llm_calls"):
            try:
                rows = read_rows(directories[session["id"]], name)
                records[name] = [row for row in rows if row["session_id"] == session["id"]]
            except OSError, ValueError, KeyError, TypeError:
                unavailable("assistant_state_unavailable", name)
        return session, records


def freeze_state(case, ctx):
    from app.services.instrument_snapshot import require_instrument_snapshot

    if (
        not isinstance(case.input.get("pid"), str)
        or not case.input["pid"].strip()
        or type(case.input.get("task")) is not int
        or case.input["task"] not in (1, 2)
    ):
        unavailable("assistant_input_unavailable")
    turn = case.input.get("turn")
    if type(turn) is not int or turn < 1:
        unavailable("assistant_turn_unavailable")
    try:
        session, records = load_records(case, ctx)

        models = models_by_name()

        # Raw exports carry every column, including nulls. Missing state is not a model default.
        for name, model in [
            ("sessions", models["SessionModel"]),
            *[(name, models[RECORDS[name]]) for name, cls in RECORDS.items()],
        ]:
            rows = [session] if name == "sessions" else records[name]
            identities = set()
            for row in rows:
                require_fields(model, row)
                identity = tuple(row[column.name] for column in model.__table__.primary_key)
                if identity in identities:
                    unavailable("assistant_duplicate_record", name, ".".join(column.name for column in model.__table__.primary_key))
                identities.add(identity)
        try:
            require_instrument_snapshot(session["instrument_snapshot"])
        except ValueError:
            unavailable("assistant_state_unavailable", "sessions", "instrument_snapshot")
        if session["instrument_snapshot"].get("assistant_persona") != "generic_v3":
            unavailable("assistant_persona_unsupported", "sessions", "instrument_snapshot")
        if session["policy"].get("raw_content_opt_in") is not True or session.get("raw_content_purged_at"):
            unavailable("assistant_content_unavailable", "sessions", "raw_content_purged_at")
        messages = sorted(records["workspace_messages"], key=lambda row: row["seq"])
        candidates = [row for row in messages if row["role"] == "candidate"]
        if turn > len(candidates):
            unavailable("assistant_turn_unavailable")
        message = candidates[turn - 1]
        events = sorted(records["events"], key=lambda row: row["stream_position"])
        if [row["stream_position"] for row in events] != list(range(1, len(events) + 1)) or [
            row["seq"] for row in messages
        ] != list(range(1, len(messages) + 1)):
            unavailable("assistant_history_incomplete", "events", "stream_position")
        appended = [
            row
            for row in events
            if row["event_type"] == "workspace_message_appended"
            and row["payload"]["message_id"] == message["message_id"]
        ]
        if len(appended) != 1:
            unavailable("assistant_message_event_unavailable", "events", "payload")
        request_event = appended[0]
        starts = [
            row
            for row in events
            if row["event_type"] == "assistant_turn_started"
            and row["payload"].get("request_message_id") == message["message_id"]
        ]
        boundary = starts[0] if starts else request_event
        cutoff = timestamp(boundary["occurred_at"])
        if boundary["stream_position"] < request_event["stream_position"]:
            unavailable("assistant_boundary_ambiguous", "events", "occurred_at")
        if not starts:
            following = [row for row in events if row["stream_position"] > request_event["stream_position"]]
            next_start = next((row for row in following if row["event_type"] == "assistant_turn_started"), None)
            until = timestamp(next_start["occurred_at"]) if next_start else None
            if any(
                next_start is None or row["stream_position"] < next_start["stream_position"] for row in following
            ) or any(
                cutoff < timestamp(value) and (until is None or timestamp(value) < until)
                for name in RECORDS
                if name != "events"
                for row in records[name]
                for key, value in row.items()
                if key.endswith("_at") and value is not None
            ):
                unavailable("assistant_boundary_ambiguous", "events", "occurred_at")
        earlier = [
            row for row in events if row["stream_position"] < boundary["stream_position"] and row is not request_event
        ]
        if any(row["event_type"] == "session_submitted" for row in earlier):
            unavailable("assistant_session_already_submitted", "events", "event_type")
        before_messages = [row for row in messages if row is not message and timestamp(row["created_at"]) < cutoff]
        conversation_items(
            sorted([*earlier, request_event], key=lambda row: row["stream_position"]),
            {row["message_id"]: row for row in [*before_messages, message]},
        )
        if {row["payload"]["message_id"] for row in earlier if row["event_type"] == "workspace_message_appended"} != {
            row["message_id"] for row in before_messages
        }:
            unavailable("assistant_history_incomplete", "events", "stream_position")
        if any(
            timestamp(row["created_at"]) == cutoff
            for name in (
                "artifacts",
                "artifact_revisions",
                "workspace_context_items",
                "changesets",
                "staged_outputs",
                "workspace_tool_invocations",
            )
            for row in records[name]
        ):
            unavailable("assistant_boundary_ambiguous", "events", "occurred_at")
        revisions = {}
        for row in records["artifact_revisions"]:
            revisions.setdefault(row["artifact_id"], []).append(row)
        for artifact in records["artifacts"]:
            history = revisions.get(artifact["artifact_id"])
            if not history:
                unavailable("assistant_revision_history_incomplete", "artifact_revisions", "revision_number")
            if sorted(row["revision_number"] for row in history) != list(range(1, len(history) + 1)):
                unavailable("assistant_revision_history_incomplete", "artifact_revisions", "revision_number")
        artifacts = artifacts_before(records["artifacts"], revisions, cutoff)
        for artifact in artifacts:
            artifact["updated_at"] = artifact.pop("latest_revision")["created_at"]
        frozen = {
            "boundary_at": cutoff.isoformat(),
            "session": deepcopy(session),
            "message": message,
            "request_event": request_event,
            "artifacts": artifacts,
            "events": earlier,
            "workspace_messages": before_messages,
        }
        for name in (
            "artifact_revisions",
            "workspace_context_items",
            "workspace_tool_invocations",
            "changesets",
            "staged_outputs",
        ):
            frozen[name] = deepcopy([row for row in records[name] if timestamp(row["created_at"]) < cutoff])
        allowed_messages = {row["message_id"] for row in before_messages}
        for row in frozen["workspace_context_items"]:
            if row["consumed_by_request_message_id"] not in allowed_messages:
                row["consumed_by_request_message_id"] = None
            if row["removed_at"] and timestamp(row["removed_at"]) >= cutoff:
                row["removed_at"] = None
        if not set(message["metadata"].get("context_item_ids", [])) <= {
            row["context_item_id"] for row in frozen["workspace_context_items"]
        }:
            unavailable("assistant_context_unavailable", "workspace_context_items", "source_id")
        artifact_ids = {row["artifact_id"] for row in artifacts}
        revision_ids = {row["revision_id"] for row in frozen["artifact_revisions"]}
        for row in frozen["artifact_revisions"]:
            if (
                row["artifact_id"] not in artifact_ids
                or row["parent_revision_id"]
                and row["parent_revision_id"] not in revision_ids
                or row["content_purged_at"]
                or row["content"] is None
            ):
                column = (
                    "artifact_id" if row["artifact_id"] not in artifact_ids else
                    "parent_revision_id" if row["parent_revision_id"] and row["parent_revision_id"] not in revision_ids else
                    "content_purged_at" if row["content_purged_at"] else "content"
                )
                unavailable("assistant_revision_history_incomplete", "artifact_revisions", column)
        for row in frozen["workspace_context_items"]:
            if row["source_kind"] == "artifact_revision":
                valid = row["source_id"] in artifact_ids and row["source_revision_id"] in revision_ids
            else:
                valid = row["source_kind"] == "assistant_message" and row["source_id"] in allowed_messages
            if not valid:
                unavailable("assistant_context_unavailable", "workspace_context_items", "source_id")
        for row in earlier:
            if row["event_type"] == "workspace_deliverable_selection_changed":
                payload = row["payload"]
                if payload.get("artifact_id") and (
                    payload["artifact_id"] not in artifact_ids or payload["artifact_revision_id"] not in revision_ids
                ):
                    unavailable("assistant_selection_unavailable", "events", "payload")
        for row in frozen["workspace_tool_invocations"]:
            if not row["completed_at"] or timestamp(row["completed_at"]) >= cutoff:
                unavailable("assistant_tool_boundary_unavailable", "workspace_tool_invocations", "completed_at")
        for row in frozen["changesets"]:
            if any(row[key] and timestamp(row[key]) >= cutoff for key in ("decided_at", "applied_at")):
                unavailable("assistant_changeset_boundary_unavailable", "changesets", "decided_at.applied_at")
        for name in RECORDS:
            for row in frozen[name]:
                if row["session_id"] != session["id"] or row["tenant_id"] != session["tenant_id"]:
                    unavailable("assistant_export_scope_mismatch", name, "session_id.tenant_id")
        if message["tenant_id"] != session["tenant_id"]:
            unavailable("assistant_export_scope_mismatch", "workspace_messages", "tenant_id")
        # Workspace sessions start active; exported terminal state belongs to the later run.
        frozen["session"].update(
            status="active", final_response=None, feedback_instance_content=None, updated_at=cutoff.isoformat()
        )
        if "submit_source" in frozen["session"]:
            frozen["session"]["submit_source"] = None
        frozen["llm_calls"] = turn_calls(records["llm_calls"], events, message["message_id"])
        return frozen
    except LabError:
        raise
    except OSError, json.JSONDecodeError, ReplayError:
        unavailable("assistant_state_unavailable")


def turn_calls(calls, events, message_id):
    calls = [
        row
        for row in calls
        if row.get("purpose") == "candidate_workspace_assistant_turn" and row.get("winner") is not False
    ]
    selected = [row for row in calls if row.get("request_message_id") == message_id]
    if not selected:
        terminals = {"assistant_turn_completed", "assistant_turn_failed", "assistant_turn_cancelled"}
        starts = [row for row in events if row["event_type"] == "assistant_turn_started"]
        selected_starts = [row for row in starts if row["payload"].get("request_message_id") == message_id]
        ends = [
            row
            for row in events
            if row["event_type"] in terminals and row["payload"].get("request_message_id") == message_id
        ]
        if len(selected_starts) != 1 or len(ends) != 1:
            unavailable("assistant_calls_ambiguous", "llm_calls", "request_message_id")
        start, end = selected_starts[0], ends[0]
        lower, upper = timestamp(start["occurred_at"]), timestamp(end["occurred_at"])
        if (
            lower > upper
            or start["stream_position"] >= end["stream_position"]
            or start["payload"].get("assistant_turn_id") != end["payload"].get("assistant_turn_id")
        ):
            unavailable("assistant_calls_ambiguous", "llm_calls", "request_message_id")
        for other in starts:
            if other is start:
                continue
            other_ends = [
                row
                for row in events
                if row["event_type"] in terminals
                and row["payload"].get("assistant_turn_id") == other["payload"].get("assistant_turn_id")
            ]
            if timestamp(other["occurred_at"]) <= upper and (
                len(other_ends) != 1 or timestamp(other_ends[0]["occurred_at"]) >= lower
            ):
                unavailable("assistant_calls_ambiguous", "llm_calls", "request_message_id")
        selected = [
            row for row in calls if not row.get("request_message_id") and lower <= timestamp(row["created_at"]) <= upper
        ]
    return sorted(selected, key=lambda row: (timestamp(row["created_at"]), row["id"]))


def remap(value, ids, key=""):
    if isinstance(value, dict):
        return {key: remap(item, ids, key) for key, item in value.items()}
    if isinstance(value, list):
        return [remap(item, ids, key) for item in value]
    if isinstance(value, str) and (key == "id" or key.endswith(("_id", "_ids")) or key == "created_by_subject"):
        return ids.get(value, value)
    return value
