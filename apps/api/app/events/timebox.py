"""Pause intervals follow stream order even when server timestamps overlap."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

PAUSE_EVENTS = ("session_timebox_paused", "session_timebox_resumed")


@dataclass(frozen=True)
class Pauses:
    count: int
    duration: timedelta
    opened_at: datetime | None
    end_is_paused: bool


def pause_intervals(
    transitions: Iterable[tuple[str, datetime]], *, start: datetime | None = None, end: datetime | None = None,
) -> Pauses:
    count = 0
    duration = timedelta()
    opened = None
    end_is_paused = False
    for kind, at in transitions:
        if kind == "session_timebox_paused":
            count += 1
            opened = max(start, at) if start is not None else at
        elif kind == "session_timebox_resumed" and opened is not None:
            # Pause includes its start. An action at the resume timestamp counts as active.
            if end is not None and opened <= end < at:
                end_is_paused = True
            closed = min(end, at) if end is not None else at
            duration += max(timedelta(), closed - opened)
            opened = None
    if end is not None and opened is not None:
        if opened <= end:
            end_is_paused = True
        duration += max(timedelta(), end - opened)
    return Pauses(count, duration, opened, end_is_paused)
