from datetime import datetime

from app.events.timebox import PAUSE_EVENTS, pause_intervals


def time_to_first_action_ms(events: list[dict], clock_events: list[dict]) -> int | None:
    first_action = None
    started_at = next(
        (
            event.get("occurred_at") or event.get("created_at")
            for event in events
            if event.get("event_type") == "session_started"
        ),
        None,
    )
    qualifying_action_types = {
        "artifact_revision_saved",
        "assistant_message",
        "assistant_turn_started",
        "changeset_allowed",
        "changeset_chat_opened",
        "changeset_denied",
        "python_code_run",
        "sql_query_error",
        "sql_query_run",
        "verification_step_completed",
        "workspace_artifact_opened",
        "workspace_message_appended",
    }
    if isinstance(started_at, str):
        try:
            started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            first_action_at = next(
                (
                    event.get("occurred_at") or event.get("created_at")
                    for event in events
                    if event.get("event_type") in qualifying_action_types
                ),
                None,
            )
            if isinstance(first_action_at, str):
                action = datetime.fromisoformat(
                    first_action_at.replace("Z", "+00:00")
                )
                paused = pause_intervals(
                    ((event["event_type"], datetime.fromisoformat(event["occurred_at"]))
                     for event in clock_events if event.get("event_type") in PAUSE_EVENTS
                     and event.get("producer") == "session_lifecycle" and event.get("actor") == "system"
                     and event.get("trust_class") == "server_authoritative"),
                    start=started, end=action,
                )
                first_action = max(
                    0, int((action - started - paused.duration).total_seconds() * 1000)
                )
        except ValueError:
            first_action = None
    return first_action
