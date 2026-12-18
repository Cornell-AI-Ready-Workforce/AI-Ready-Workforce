"""Assistant turn progress in the candidate conversation read (L530).

A turn's steps are its model calls and its tool calls, in step order. A finished model call comes from its
llm_call_records row: the provider writes the row (created_at) after the call returns, and latency_ms runs from
the call's start. The call in flight comes from the live progress store; the durable row of that call wins.
A tool call comes from its candidate_workspace_tool_invocations row. A step still running when its turn ended
keeps ended_at null, and a model call without a record yet shows as one step without a heading. Headings are
model text, so every read filters them, for every assistant persona.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.orm import aliased

from app.core.workspace_errors import WorkspaceConflictError
from app.db.router import get_session_for_tenant
from app.models.events import EventLogModel
from app.models.workspace import CandidateWorkspaceToolInvocationModel
from app.services.assistant_read_batch import batch_paths
from app.services.assistant_read_truncation import AssistantToolError
from app.services.candidate_workspace import artifact_path
from app.services.candidate_workspace_turn import turn_progress_store

logger = logging.getLogger("aiw.turn_progress")

TURN_OUTCOMES = {
    "assistant_turn_completed": "completed",
    "assistant_turn_cancelled": "stopped",
    "assistant_turn_failed": "failed",
}

# The past tense of each tool's running label, for a finished call without its own label.
FINISHED_FALLBACK_LABELS = {
    "read": "Read a file",
    "glob": "Searched the workspace",
    "grep": "Searched the workspace",
    "shell": "Ran a read-only command",
    "write": "Drafted changes",
    "edit": "Drafted changes",
    "patch": "Drafted changes",
    "todo": "Planned work",
    "question": "Asked a question",
}
PROPOSED_CHANGES = "Proposed changes to "


def _read_path(arguments: dict[str, Any], artifacts_by_id: dict[str, dict[str, Any]], artifact_paths: set[str]) -> str:
    """The workspace path a read call names by path or by artifact id, or "" when it names none."""
    raw_path = arguments.get("path")
    path = raw_path.strip() if isinstance(raw_path, str) else ""
    if path not in artifact_paths:
        artifact_id = arguments.get("artifact_id")
        artifact = artifacts_by_id.get(artifact_id) if isinstance(artifact_id, str) else None
        path = artifact_path(artifact) if artifact is not None else ""
    return path if path in artifact_paths else ""


def _read_names(arguments: dict[str, Any], artifacts_by_id: dict[str, dict[str, Any]], paths: set[str]) -> str:
    if "paths" not in arguments:
        return _read_path(arguments, artifacts_by_id, paths).rsplit("/", 1)[-1]
    try:
        requested = batch_paths(arguments)
    except AssistantToolError:
        return ""
    return ", ".join(path.rsplit("/", 1)[-1] for path in requested if path in paths)


def _active_assistant_activity_label(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    artifacts_by_id: dict[str, dict[str, Any]],
    artifact_paths: set[str],
    assistant_mode: str,
    assistant_persona: str | None,
) -> str:
    fallback = "Working"
    if tool_name == "read":
        fallback = "Reading a file"
        names = _read_names(arguments, artifacts_by_id, artifact_paths)
        label = f"Reading {names}" if names else fallback
    elif tool_name in {"edit", "patch", "write"}:
        fallback = "Drafting changes"
        label = fallback
    elif tool_name in {"glob", "grep"}:
        fallback = "Searching workspace"
        label = fallback
    elif tool_name == "shell":
        fallback = "Checking workspace"
        label = fallback
    elif tool_name == "question":
        fallback = "Preparing a question"
        label = fallback
    else:
        label = fallback

    if assistant_persona == "generic_v3":
        return label
    return _candidate_label(label, mode=assistant_mode) or fallback


def _candidate_label(label: str, *, mode: str) -> str | None:
    """The tool label a candidate may see, or None when a forbidden term or the output filter rejects it."""
    from app.services.assistant import (
        _output_violates_candidate_policy,
        _sanitize_candidate_output,
    )

    visible = _sanitize_candidate_output(label)
    forbidden_terms = ("score", "rubric", "confidence", "reviewer")
    if any(term in visible.lower() for term in forbidden_terms) or _output_violates_candidate_policy(visible, mode=mode):
        return None
    return visible


def _candidate_heading(heading: str | None, *, mode: str) -> str | None:
    """The heading a candidate may see, or None (shown as "Thinking") when the output filter rejects it."""
    if heading is None:
        return None
    from app.services.assistant import (
        _output_violates_candidate_policy,
        _sanitize_candidate_output,
    )

    visible = _sanitize_candidate_output(heading).strip()
    return visible if visible and not _output_violates_candidate_policy(visible, mode=mode) else None


def _finished_activity_label(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    failed: bool,
    artifacts_by_id: dict[str, dict[str, Any]],
    artifact_paths: set[str],
    assistant_mode: str,
    assistant_persona: str | None,
) -> str:
    """One label per finished tool call: the files it read or changed, or the past tense of its running label."""
    suffix = " — failed" if failed else ""
    fallback = FINISHED_FALLBACK_LABELS.get(tool_name, "Worked") + suffix
    raw_paths: list[Any]
    if tool_name == "read":
        names = _read_names(arguments, artifacts_by_id, artifact_paths)
        if not names:
            return fallback
        prefix = "Read request for " if "paths" in arguments else "Read "
        label = prefix + names + suffix
    elif tool_name in {"write", "edit", "patch"}:
        entries = arguments.get("changes" if tool_name == "edit" else "files")
        prefix = PROPOSED_CHANGES
        raw_paths = [entry.get("path") for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []
        paths = dict.fromkeys(path.strip() for path in raw_paths if isinstance(path, str) and path.strip())
        if not paths:
            return fallback
        label = prefix + ", ".join(path.rsplit("/", 1)[-1] for path in paths) + suffix
    else:
        return fallback
    if assistant_persona == "generic_v3":
        return label
    return _candidate_label(label, mode=assistant_mode) or fallback


def read_live_step(tenant_id: str, session_id: str, assistant_turn_id: str) -> dict[str, Any] | None:
    """The turn's in-flight model call. An unreachable store leaves the durable steps only."""
    try:
        return turn_progress_store.read(tenant_id, session_id, assistant_turn_id)
    except RedisError as exc:
        # Ids and the error type only, in the message as JSON like turn_progress_write_failed: the production
        # log format drops ``extra``.
        logger.error(json.dumps({
            "event": "turn_progress_read_failed", "tenant_id": tenant_id, "session_id": session_id,
            "assistant_turn_id": assistant_turn_id, "error_type": type(exc).__name__,
        }))
        return None


def live_turn_progress(session_id: str, *, tenant_id: str) -> dict[str, Any] | None:
    """The live entry of the session's newest started turn while that turn has no terminal event."""
    newest = (
        select(EventLogModel.payload["assistant_turn_id"].as_string().label("assistant_turn_id"))
        .where(
            EventLogModel.tenant_id == tenant_id,
            EventLogModel.session_id == session_id,
            EventLogModel.event_type == "assistant_turn_started",
        )
        .order_by(EventLogModel.stream_position.desc())
        .limit(1)
        .subquery()
    )
    terminal = aliased(EventLogModel)
    with get_session_for_tenant(tenant_id) as db:
        assistant_turn_id = db.scalar(select(newest.c.assistant_turn_id).where(~(
            select(terminal.id).where(
                terminal.tenant_id == tenant_id,
                terminal.session_id == session_id,
                terminal.event_type.in_(TURN_OUTCOMES),
                terminal.payload["assistant_turn_id"].as_string() == newest.c.assistant_turn_id,
            ).exists()
        )))
    return read_live_step(tenant_id, session_id, assistant_turn_id) if assistant_turn_id else None


def _invocations_by_turn(tenant_id: str, session_id: str) -> dict[str, list[dict[str, Any]]]:
    """Every tool invocation of the session in one indexed read, without results."""
    model = CandidateWorkspaceToolInvocationModel
    with get_session_for_tenant(tenant_id) as db:
        # Read the whole arguments column: a jsonb cast or JSON path extraction fails on a NUL escape (#420).
        rows = db.execute(
            select(
                model.invocation_id, model.assistant_turn_id, model.step_index, model.tool_name, model.arguments,
                model.status, model.created_at, model.completed_at,
            )
            .where(model.tenant_id == tenant_id, model.session_id == session_id)
            .order_by(model.assistant_turn_id, model.step_index)
        ).mappings().all()
    by_turn: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_turn.setdefault(row["assistant_turn_id"], []).append(dict(row))
    return by_turn


def _tool_step(row: dict[str, Any], label_context: dict[str, Any], interrupted: bool | None) -> dict[str, Any]:
    """One step per tool call. interrupted is None in the live turn, where a requested call is still running."""
    arguments = row["arguments"]
    if not isinstance(arguments, dict):
        raise WorkspaceConflictError("candidate_workspace_conversation_malformed")
    if interrupted is None and row["status"] == "requested":
        label = _active_assistant_activity_label(tool_name=row["tool_name"], arguments=arguments, **label_context)
        return {"kind": "tool", "label": label, "started_at": row["created_at"], "ended_at": None}
    # An ended turn shows an interrupted call by its finished label and no end; the read marks it stopped.
    label = _finished_activity_label(
        tool_name=row["tool_name"], arguments=arguments,
        failed=not interrupted and (row["status"] == "failed" or row.get("refused", False)),
        **label_context,
    )
    return {
        "kind": "tool", "label": label, "started_at": row["created_at"],
        "ended_at": None if interrupted else row["completed_at"],
    }


def _interruption(
    outcome: str, terminal_event: dict[str, Any], tool_events: list[dict[str, Any]],
) -> Callable[[dict[str, Any]], bool]:
    """Whether the end of an ended turn interrupted a tool call."""
    if outcome == "stopped":
        # Stop takes its occurred_at before the session lock, and a call finishes inside the lock. So the stream
        # order decides: a call whose finish event sits above the stop event was still running at the stop.
        stop_position = int(terminal_event["stream_position"])
        finish_positions = {
            event["payload"]["assistant_tool_invocation_id"]: int(event["stream_position"])
            for event in tool_events if event["event_type"] != "assistant_workspace_tool_requested"
        }

        def stopped(row: dict[str, Any]) -> bool:
            if row["status"] == "requested":
                return True
            if row["invocation_id"] not in finish_positions:
                raise WorkspaceConflictError("candidate_workspace_conversation_malformed")
            return finish_positions[row["invocation_id"]] > stop_position

        return stopped
    # The failure close-out stamps completed_at after the failure event's occurred_at.
    cutoff = datetime.fromisoformat(terminal_event["occurred_at"]) if outcome == "failed" else None
    return lambda row: row["status"] == "requested" or (cutoff is not None and row["completed_at"] >= cutoff)


def _turn_steps(
    records: list[dict[str, Any]],
    invocations: list[dict[str, Any]],
    label_context: dict[str, Any],
    *,
    live: dict[str, Any] | None = None,
    interrupted: Callable[[dict[str, Any]], bool] | None = None,
    cutoff: datetime | None = None,
    thinking_since: datetime | None = None,
) -> list[dict[str, Any]]:
    """The steps of one turn, live (live) or ended (interrupted). A stopped or failed turn ends at cutoff."""
    mode = label_context["assistant_mode"]
    # Step index, then start time: a step's model call asks for its tool call, and a
    # continuation call reuses the step index after that tool call. The last value marks a failed tool call.
    keyed: list[tuple[int, datetime, int, dict[str, Any], bool]] = []
    for record in records:
        started_at = record["created_at"] - timedelta(milliseconds=record["latency_ms"])
        keyed.append((record["step_index"], started_at, 0, {
            "kind": "model",
            "heading": _candidate_heading(record["thought_heading"], mode=mode),
            "started_at": started_at,
            "ended_at": record["created_at"],
        }, False))
    for row in invocations:
        step = _tool_step(row, label_context, None if interrupted is None else interrupted(row))
        keyed.append((row["step_index"], row["created_at"], 1, step, step["ended_at"] is not None
                      and row["status"] == "failed"))
    keyed.sort(key=lambda item: item[:3])
    if live is not None:
        started_at = datetime.fromisoformat(live["started_at"])
        live_key = (live["step_index"], started_at, 0)
        # The live entry is the call in flight, so it shows only after every durable step. The sink writes before
        # its call and the record after it, both on the worker clock: a record of the same step replaces it.
        if (not keyed or live_key > keyed[-1][:3]) and not any(
            record["step_index"] == live["step_index"] and record["created_at"] >= started_at for record in records
        ):
            keyed.append((*live_key, {
                "kind": "model",
                "heading": _candidate_heading(live["heading"], mode=mode),
                "started_at": started_at,
                "ended_at": None,
            }, False))
    steps = [item[3] for item in keyed]
    # Stop does not abort a call: a record written after the turn ended keeps the call open when it is the last step.
    # A later step means the call had returned before that step began.
    if cutoff is not None and steps and steps[-1]["kind"] == "model" and steps[-1]["ended_at"] > cutoff:
        steps[-1]["ended_at"] = None
    # A turn that ended with no step, or after a finished tool call, was in a model call. Until the call's record
    # lands and takes this place, the call shows as Thinking. A failed tool call fails its turn, and a turn that
    # ends after a returned call never writes another record, so neither gets this step.
    if thinking_since is not None and (not keyed or (
        steps[-1]["kind"] == "tool" and steps[-1]["ended_at"] is not None and not keyed[-1][4]
    )):
        steps.append({
            "kind": "model", "heading": None, "started_at": steps[-1]["ended_at"] if steps else thinking_since,
            "ended_at": None,
        })
    return steps


def turn_labels(artifacts_by_id: dict[str, dict], session: dict) -> dict:
    mode = str((session.get("policy") or {}).get("assistant_mode", "assessment")).strip().lower()
    return {
        "artifacts_by_id": artifacts_by_id,
        "artifact_paths": {artifact_path(artifact) for artifact in artifacts_by_id.values()},
        "assistant_mode": mode if mode in {"practice", "assessment_ai_assisted"} else "assessment",
        "assistant_persona": (session.get("_instrument_snapshot") or {}).get("assistant_persona"),
    }


def turn_progress(
    stream: Any,
    starts: dict[str, tuple[str, dict[str, Any]]],
    terminals: dict[str, tuple[str, dict[str, Any]]],
    active_turn: dict[str, Any] | None,
    *,
    tool_events: dict[str, list[dict[str, Any]]],
    label_context: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Set active_turn["progress"]; return an assistant_turn item per ended turn and the live entry read."""
    if not starts and not terminals:
        return [], None
    records: dict[str, list[dict[str, Any]]] = {}
    for record in stream.llm_call_records:
        if record["assistant_turn_id"] in starts and record["step_index"] is not None:
            records.setdefault(record["assistant_turn_id"], []).append(record)
    invocations = _invocations_by_turn(stream.tenant_id, stream.session_id) if starts else {}
    # A refused change completes its invocation so the model can retry. Its prepare event
    # marks the failed step without loading the full tool results into every poll.
    refused = {
        event["payload"]["assistant_tool_invocation_id"]
        for event in stream.events
        if event["event_type"] == "assistant_changeset_prepare_failed"
        and event["payload"].get("assistant_tool_invocation_id")
    }
    for rows in invocations.values():
        for row in rows:
            row["refused"] = row["invocation_id"] in refused
    live = None
    if active_turn is not None:
        turn_id = active_turn["assistant_turn_id"]
        live = read_live_step(stream.tenant_id, stream.session_id, turn_id)
        active_turn["progress"] = {
            "steps": _turn_steps(records.get(turn_id, []), invocations.get(turn_id, []), label_context, live=live),
        }
    items = []
    for turn_id, (request_message_id, terminal_event) in terminals.items():
        item = {"kind": "assistant_turn", "assistant_turn_id": turn_id, "request_message_id": request_message_id}
        if turn_id not in starts:
            # A stop before the turn started: the turn begins and ends at the stop, with no steps.
            cancelled_at = terminal_event["payload"]["cancelled_at"]
            items.append({
                **item, "stream_position": int(terminal_event["stream_position"]), "started_at": cancelled_at,
                "ended_at": cancelled_at, "outcome": "stopped", "steps": [],
            })
            continue
        start_event = starts[turn_id][1]
        outcome = TURN_OUTCOMES[terminal_event["event_type"]]
        ended = outcome != "completed"
        # The step limit fails a turn after its last tool call, without another model call.
        in_call = ended and terminal_event["payload"].get("error_code") != "assistant_turn_tool_step_limit_exceeded"
        items.append({
            **item,
            # The start position puts the turn above the reply, change set, failure or stop it led to.
            "stream_position": int(start_event["stream_position"]),
            "started_at": start_event["occurred_at"],
            "ended_at": terminal_event["occurred_at"],
            "outcome": outcome,
            # An ended turn reads no live entry.
            "steps": _turn_steps(
                records.get(turn_id, []), invocations.get(turn_id, []), label_context,
                interrupted=_interruption(outcome, terminal_event, tool_events.get(turn_id, [])),
                cutoff=datetime.fromisoformat(terminal_event["occurred_at"]) if ended else None,
                thinking_since=datetime.fromisoformat(start_event["occurred_at"]) if in_call else None,
            ),
        })
    return items, live
