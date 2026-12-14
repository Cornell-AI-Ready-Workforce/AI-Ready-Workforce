from datetime import datetime

from app.events.timebox import PAUSE_EVENTS, pause_intervals


def time_to_first_action_ms(events: list[dict], clock_events: list[dict]) -> int | None:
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
    if not isinstance(started_at, str):
        return None
    try:
        started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        transitions = [
            (event["event_type"], datetime.fromisoformat(event["occurred_at"]))
            for event in clock_events
            if event.get("event_type") in PAUSE_EVENTS
            and event.get("producer") == "session_lifecycle"
            and event.get("actor") == "system"
            and event.get("trust_class") == "server_authoritative"
        ]
        for event in events:
            if event.get("event_type") not in qualifying_action_types:
                continue
            timestamp = event.get("occurred_at") or event.get("created_at")
            if not isinstance(timestamp, str):
                return None
            action = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            paused = pause_intervals(transitions, start=started, end=action)
            if paused.end_is_paused:
                continue
            return max(0, int((action - started - paused.duration).total_seconds() * 1000))
    except ValueError:
        return None
    return None
