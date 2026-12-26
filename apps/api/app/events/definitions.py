"""Producer and event contracts shared by the registry."""

from dataclasses import dataclass

from app.events.envelope import Actor, EVENT_PAYLOAD_SCHEMA_VERSION, TrustClass
from app.events.timebox import PAUSE_EVENTS


@dataclass(frozen=True)
class Producer:
    name: str
    actor: Actor
    trust_class: TrustClass


@dataclass(frozen=True)
class EventDefinition:
    """Producer, privacy, scoring, and payload version contract for an event type.

    Appends check producer, payload version and type-specific rules.
    Use content references for purgeable bodies.
    """

    event_type: str
    allowed_producers: frozenset[str]
    privacy_class: str
    scoring_eligible: bool = False
    payload_schema_version: str = EVENT_PAYLOAD_SCHEMA_VERSION


def _event_definition(
    event_type: str,
    *allowed_producers: str,
    privacy_class: str = "metadata",
    scoring_eligible: bool = False,
) -> EventDefinition:
    return EventDefinition(
        event_type=event_type,
        allowed_producers=frozenset(allowed_producers),
        privacy_class=privacy_class,
        scoring_eligible=scoring_eligible,
    )


# Registered producers, keyed by the name each call site passes to append_events.
PRODUCERS: dict[str, Producer] = {
    "session_ingest": Producer(
        "session_ingest", Actor.CANDIDATE, TrustClass.CLIENT_OBSERVED
    ),
    "session_lifecycle": Producer(
        "session_lifecycle", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "candidate_workspace": Producer(
        "candidate_workspace", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "candidate_workspace_system": Producer(
        "candidate_workspace_system", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant": Producer(
        "assistant", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_tools": Producer(
        "assistant_tools", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_changeset": Producer(
        "assistant_changeset", Actor.ASSISTANT, TrustClass.SERVER_AUTHORITATIVE
    ),
    "assistant_feedback": Producer(
        "assistant_feedback", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "deliverables": Producer(
        "deliverables", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "oral_responses": Producer(
        "oral_responses", Actor.CANDIDATE, TrustClass.SERVER_AUTHORITATIVE
    ),
    "execution_runtime": Producer(
        "execution_runtime", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
    "scorer": Producer("scorer", Actor.SCORER, TrustClass.SERVER_AUTHORITATIVE),
    "reviewer": Producer(
        "reviewer", Actor.REVIEWER, TrustClass.SERVER_AUTHORITATIVE
    ),
    # WS10 A2: retention purge appends a `raw_content_purged` fact (append-only,
    # never a row rewrite). Actor is the automated retention system.
    "retention": Producer(
        "retention", Actor.SYSTEM, TrustClass.SERVER_AUTHORITATIVE
    ),
}


# Research telemetry. Scoring never reads these event types.
RESEARCH_TELEMETRY_EVENT_TYPES = frozenset({
    "candidate_paste", "tab_visibility_changed", "window_focus_changed", "turn_lease_lost", *PAUSE_EVENTS,
})
