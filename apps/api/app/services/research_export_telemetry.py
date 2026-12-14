"""Summarize recorded event telemetry for research exports."""

from app.events.timebox import PAUSE_EVENTS, pause_intervals
from app.models.events import EventLogModel

TELEMETRY_COLUMNS = {
    "hidden_seconds_total": "FLOAT",
    "paused_seconds_total": "FLOAT",
    **dict.fromkeys((
        "paste_count", "paste_chars_max", "paste_chars_total", "hidden_count", "blurred_count", "paused_count",
    ), "INTEGER"),
}


def _telemetry_summary(events: list[EventLogModel]) -> dict[str, int | float]:
    summary = {"paste_count": 0, "paste_chars_max": 0, "paste_chars_total": 0,
               "hidden_count": 0, "hidden_seconds_total": 0.0, "blurred_count": 0}
    anchors = {row.event_type: row.occurred_at for row in events
               if row.event_type in {"session_started", "session_timebox_started", "session_submitted"}}
    start = anchors.get("session_timebox_started", anchors.get("session_started"))
    submitted = anchors.get("session_submitted")
    pauses = pause_intervals(
        ((row.event_type, row.occurred_at) for row in events if row.event_type in PAUSE_EVENTS),
        start=start, end=submitted,
    )
    summary["paused_count"] = pauses.count
    summary["paused_seconds_total"] = pauses.duration.total_seconds()
    end_ms = max(0, (submitted - start - pauses.duration).total_seconds() * 1000) if start and submitted else None
    hidden_at = None
    blurred = False
    signals = [row for row in events if row.event_type in {
        "candidate_paste", "tab_visibility_changed", "window_focus_changed",
    }]
    for row in sorted(signals, key=lambda row: row.payload["at_ms_from_start"]):
        payload = row.payload
        at_ms = payload["at_ms_from_start"]
        if end_ms is not None:
            at_ms = min(at_ms, end_ms)
        if row.event_type == "candidate_paste":
            summary["paste_count"] += 1
            summary["paste_chars_max"] = max(summary["paste_chars_max"], payload["chars"])
            summary["paste_chars_total"] += payload["chars"]
        elif row.event_type == "tab_visibility_changed":
            if payload["state"] == "hidden" and hidden_at is None:
                summary["hidden_count"] += 1
                hidden_at = at_ms
            elif payload["state"] == "visible" and hidden_at is not None:
                summary["hidden_seconds_total"] += (at_ms - hidden_at) / 1000
                hidden_at = None
        else:
            if payload["state"] == "blurred" and not blurred:
                summary["blurred_count"] += 1
            blurred = payload["state"] == "blurred"
    if hidden_at is not None and end_ms is not None:
        summary["hidden_seconds_total"] += (end_ms - hidden_at) / 1000
    return summary
