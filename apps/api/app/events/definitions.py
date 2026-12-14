"""Producer and event contracts shared by the registry."""

from dataclasses import dataclass

from app.events.envelope import Actor, EVENT_PAYLOAD_SCHEMA_VERSION, TrustClass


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
