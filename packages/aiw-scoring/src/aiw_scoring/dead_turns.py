"""Unfinished AI turns, their recovery, and deliverable-output session classes."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class DeadTurn:
    started: dict[str, Any]
    kind: str
    anchor: dict[str, Any]
    last_step: str | None
    wait_seconds: float
    recovered: bool
    change_revision_ids: list[str]
    wait_fallback: bool = False
    started_after_submission: bool = False


def detect_dead_turns(events: Iterable[dict[str, Any]]) -> tuple[int, list[DeadTurn]]:
    """Count distinct started turns and describe those without completion in one session."""
    turns: dict[str, list[dict[str, Any]]] = defaultdict(list)
    starts: dict[str, dict[str, Any]] = {}
    events = sorted(events, key=lambda e: e["stream_position"])
    submitted_position = next(
        (
            event["stream_position"]
            for event in events
            if event["event_type"] == "session_submitted"
        ),
        None,
    )
    for event in events:
        kind, payload = event["event_type"], event["payload"] or {}
        if not kind.startswith("assistant_"):
            continue
        turn_id = payload.get("assistant_turn_id")
        if kind == "assistant_turn_started":
            if not turn_id:
                raise ValueError("assistant_turn_started is missing assistant_turn_id")
            starts.setdefault(turn_id, event)
        if turn_id:
            turns[turn_id].append(event)
    completed_starts = [
        started["stream_position"]
        for turn_id, started in starts.items()
        if any(e["event_type"] == "assistant_turn_completed" for e in turns[turn_id])
    ]
    last_completed_start = max(completed_starts, default=-1)
    applied = [
        event
        for event in events
        if event["event_type"] == "changeset_applied"
        and (event["payload"] or {}).get("status") == "applied"
    ]
    dead = []
    for turn_id, started in starts.items():
        steps = turns[turn_id]
        if any(e["event_type"] == "assistant_turn_completed" for e in steps):
            continue
        terminal = None
        kind = "silent"
        for status in ("cancelled", "failed"):
            terminal = next(
                (e for e in steps if e["event_type"] == f"assistant_turn_{status}"), None
            )
            if terminal is not None:
                kind = status
                break
        last_step = None
        if kind == "silent":
            last = steps[-1]
            last_kind = last["event_type"]
            tool = (last["payload"] or {}).get("tool_name")
            labels = {
                "assistant_turn_started": "turn started",
                "assistant_message": "message checked",
                "assistant_changeset_prepared": "change prepared",
                "assistant_changeset_prepare_completed": "change prepared",
                "assistant_changeset_prepare_failed": "change preparation failed",
                "assistant_turn_resume_claimed": "resume claimed",
            }
            last_step = labels.get(last_kind)
            if last_kind in {
                "assistant_workspace_tool_requested",
                "assistant_workspace_tool_completed",
            }:
                if tool in ("read", "write", "edit", "todo"):
                    last_step = f"{tool} {last_kind.rsplit('_', 1)[1]}"
            if last_step is None:
                raise ValueError(
                    f"unmapped assistant last step: event_type={last_kind!r}, tool_name={tool!r}"
                )
        anchor = terminal or steps[-1]
        cancelled_at = (anchor["payload"] or {}).get("cancelled_at")
        wait_fallback = kind == "cancelled" and not cancelled_at
        stopped_at = cancelled_at if kind == "cancelled" and cancelled_at else anchor["occurred_at"]
        wait_seconds = (
            datetime.fromisoformat(stopped_at) - datetime.fromisoformat(started["occurred_at"])
        ).total_seconds()
        # Preparation events carry both ids. A candidate's own save is not an AI change.
        changesets = {
            (step["payload"] or {}).get("changeset_id")
            for step in steps
            if step["event_type"]
            in {"assistant_changeset_prepared", "assistant_changeset_prepare_completed"}
        } - {None}
        linked_applied = [
            event for event in applied if event["payload"].get("changeset_id") in changesets
        ]
        if kind == "silent":
            # An applied change can follow the final assistant step without a completion.
            # Keep the wait tied to that step, but place X after the saved revisions.
            anchor = max([anchor, *linked_applied], key=lambda event: event["stream_position"])
        revisions = list(
            dict.fromkeys(
                revision["revision_id"]
                for event in linked_applied
                for revision in event["payload"].get("revisions") or []
            )
        )
        dead.append(
            DeadTurn(
                started,
                kind,
                anchor,
                last_step,
                wait_seconds,
                last_completed_start > started["stream_position"],
                revisions,
                wait_fallback,
                submitted_position is not None and started["stream_position"] > submitted_position,
            )
        )
    return len(starts), dead


def first_output_position(events: Iterable[dict[str, Any]]) -> int | None:
    """First completed AI write or edit with a changeset; chat-only replies do not count."""
    return min(
        (
            event["stream_position"]
            for event in events
            if event["event_type"] == "assistant_turn_completed"
            and (event["payload"] or {}).get("changeset_id")
            and (event["payload"] or {}).get("tool_name") in {"write", "edit"}
        ),
        default=None,
    )


def session_class(dead: list[DeadTurn], first_output: int | None) -> str:
    """Classify the session using turns that started no later than submission."""
    dead = [turn for turn in dead if not turn.started_after_submission]
    if not dead:
        return "clean"
    if all(turn.recovered for turn in dead):
        return "recovered"
    return "no_output" if first_output is None else "output_then_failure"
