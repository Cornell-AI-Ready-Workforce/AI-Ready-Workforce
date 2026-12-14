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


def pause_intervals(
    transitions: Iterable[tuple[str, datetime]], *, start: datetime | None = None, end: datetime | None = None,
) -> Pauses:
    count = 0
    duration = timedelta()
    opened = None
    for kind, at in transitions:
        if kind == "session_timebox_paused":
            count += 1
            opened = max(start, at) if start is not None else at
        elif kind == "session_timebox_resumed" and opened is not None:
            closed = min(end, at) if end is not None else at
            duration += max(timedelta(), closed - opened)
            opened = None
    if end is not None and opened is not None:
        duration += max(timedelta(), end - opened)
    return Pauses(count, duration, opened)
