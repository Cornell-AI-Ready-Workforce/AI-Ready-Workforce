"""Evidence-stream event package (WS10 A1).

Envelope contract + producer registry. ``append_events`` routes through
``build_stream_events`` (validation + server-assigned envelope) and the store's
locked batch appender (position allocation + idempotency).
"""

from __future__ import annotations

from app.events.envelope import (
    Actor,
    EventStreamConflict,
    EventValidationError,
    SCHEMA_VERSION,
    StreamEvent,
    TrustClass,
    now,
)
from app.events.content import content_reference
from app.events.registry import (
    EVENT_DEFINITIONS,
    PRODUCERS,
    EventDefinition,
    Producer,
    build_stream_events,
    resolve_event_definition,
    resolve_producer,
)

__all__ = [
    "Actor",
    "EventStreamConflict",
    "EventValidationError",
    "SCHEMA_VERSION",
    "StreamEvent",
    "TrustClass",
    "now",
    "content_reference",
    "EVENT_DEFINITIONS",
    "PRODUCERS",
    "EventDefinition",
    "Producer",
    "build_stream_events",
    "resolve_event_definition",
    "resolve_producer",
]
