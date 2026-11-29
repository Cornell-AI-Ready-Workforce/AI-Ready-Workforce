"""Evidence-stream envelope contract (WS10 A1).

Every event appended to the stream carries a validated envelope: a server
assigned ``actor``, the pinned ``schema_version``, an ``occurred_at`` timestamp,
and a ``producer_event_id`` idempotency key. ``stream_position`` is allocated by
the store at append time and is not part of the pre-persist envelope.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


# The event registry and the API contract checks use these versions.
SCHEMA_VERSION = "0.3.0"
EVENT_PAYLOAD_SCHEMA_VERSION = "1.0.0"


class Actor(str, Enum):
    """Who produced an event. Assigned server-side from the producer registry —
    never trusted from client input (the payload key ``source`` is distinct)."""

    CANDIDATE = "candidate"
    ASSISTANT = "assistant"
    SCORER = "scorer"
    REVIEWER = "reviewer"
    SYSTEM = "system"


class TrustClass(str, Enum):
    """How an event may be used after its producer is authenticated server-side."""

    CLIENT_OBSERVED = "client_observed"
    SERVER_AUTHORITATIVE = "server_authoritative"
    LEGACY_UNKNOWN = "legacy_unknown"


class EventValidationError(ValueError):
    """A malformed event was rejected during envelope construction."""


class EventStreamConflict(Exception):
    """A ``producer_event_id`` was reused within a session with a different payload."""

    def __init__(self, producer_event_id: str, session_id: str | None = None) -> None:
        self.producer_event_id = producer_event_id
        self.session_id = session_id
        super().__init__(
            f"producer_event_id {producer_event_id!r} already recorded with a different payload"
        )


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class StreamEvent:
    """A validated event ready for position allocation and persistence."""

    event_type: str
    payload: dict[str, Any]
    actor: Actor
    producer: str
    trust_class: TrustClass
    occurred_at: datetime
    schema_version: str
    producer_event_id: str
    event_schema_version: str = EVENT_PAYLOAD_SCHEMA_VERSION
