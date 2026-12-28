"""WS10 A1 — evidence-stream envelope, ordering, idempotency, append-only.

Covers Part A acceptance criterion 1: validated envelopes; atomic batched
append; contiguous per-session ``stream_position``; retry with the same
``producer_event_id`` + same payload is a no-op, a different payload is an
explicit conflict; malformed events are rejected explicitly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.events import (
    Actor,
    EventStreamConflict,
    EventValidationError,
    SCHEMA_VERSION,
    build_stream_events,
)
from app.events.envelope import EVENT_PAYLOAD_SCHEMA_VERSION
from app.events.registry import upcast_event_payload
from app.models.events import EventLogModel
from app.repositories.sql_store_domains.events import SQLEventMap
from helpers import create_frozen_session
from app.repositories.runtime import session_repository


def _new_session(candidate_id: str = "candidate_stream") -> str:
    session = create_frozen_session(
        candidate_id=candidate_id,
        policy={"raw_content_opt_in": False, "retention_ttl_days": 30},
    )
    return session.id


# --- Envelope contract (pure, no DB) ---------------------------------------


def test_build_stream_events_stamps_server_envelope() -> None:
    built = build_stream_events(
        [{"event_type": "preflight_completed", "payload": {"source": "test"}}],
        producer="session_ingest",
    )
    assert len(built) == 1
    event = built[0]
    assert event.event_type == "preflight_completed"
    assert event.actor is Actor.CANDIDATE
    assert event.producer == "session_ingest"
    assert event.trust_class == "client_observed"
    assert event.event_schema_version == EVENT_PAYLOAD_SCHEMA_VERSION
    assert event.schema_version == SCHEMA_VERSION
    assert event.producer_event_id  # minted when the producer omits one
    assert event.occurred_at is not None


def test_actor_is_server_assigned_not_client_trusted() -> None:
    # A client-supplied ``actor`` key must never override the producer's actor.
    built = build_stream_events(
        [{"event_type": "preflight_completed", "payload": {}, "actor": "scorer"}],
        producer="session_ingest",
    )
    assert built[0].actor is Actor.CANDIDATE


def test_scorer_producer_maps_to_scorer_actor() -> None:
    built = build_stream_events(
        [{"event_type": "oral_response_seeded", "payload": {}}],
        producer="scorer",
    )
    assert built[0].actor is Actor.SCORER


def test_unknown_producer_is_rejected_explicitly() -> None:
    with pytest.raises(EventValidationError):
        build_stream_events([{"event_type": "x", "payload": {}}], producer="not_a_producer")


def test_unknown_event_type_is_rejected_explicitly() -> None:
    with pytest.raises(EventValidationError, match="unknown event type"):
        build_stream_events(
            [{"event_type": "invented_browser_claim", "payload": {}}],
            producer="session_ingest",
        )


def test_event_type_rejects_a_registered_but_wrong_producer() -> None:
    with pytest.raises(EventValidationError, match="producer .* is not allowed"):
        build_stream_events(
            [{"event_type": "session_started", "payload": {"source": "preflight_accepted"}}],
            producer="session_ingest",
        )


def test_payload_upcaster_is_deterministic_and_does_not_mutate_legacy_input() -> None:
    legacy = {"source": "legacy"}
    first = upcast_event_payload(
        "notice_acknowledged", legacy, from_version=SCHEMA_VERSION
    )
    second = upcast_event_payload(
        "notice_acknowledged", legacy, from_version=SCHEMA_VERSION
    )
    assert first == second == legacy
    assert first is not legacy


def test_new_append_rejects_an_unsupported_payload_schema_version() -> None:
    with pytest.raises(EventValidationError, match="new appends require"):
        build_stream_events(
            [
                {
                    "event_type": "notice_acknowledged",
                    "event_schema_version": "9.9.9",
                    "payload": {"source": "test"},
                }
            ],
            producer="session_ingest",
        )


@pytest.mark.parametrize(
    "bad_event",
    [
        {"payload": {}},  # missing event_type
        {"event_type": "", "payload": {}},  # empty event_type
        {"event_type": "ok", "payload": ["not", "a", "dict"]},  # payload not an object
    ],
)
def test_malformed_events_are_rejected_explicitly(bad_event: dict) -> None:
    with pytest.raises(EventValidationError):
        build_stream_events([bad_event], producer="session_ingest")


# --- Ordering / persistence (DB-backed) ------------------------------------


def test_append_assigns_contiguous_per_session_positions(client) -> None:
    session_id = _new_session()
    session_repository.append_events(
        session_id,
        [
            {"event_type": "preflight_completed", "payload": {"step": 1}},
            {"event_type": "notice_acknowledged", "payload": {"source": "test"}},
            {"event_type": "candidate_preflight_acknowledged", "payload": {}},
        ],
        producer="session_ingest",
    )
    session_repository.append_events(
        session_id,
        [
            {"event_type": "preflight_completed", "payload": {"step": 4}},
            {"event_type": "preflight_completed", "payload": {"step": 5}},
        ],
        producer="session_ingest",
    )

    events = session_repository.list_events(session_id)
    positions = [event["stream_position"] for event in events]
    assert positions == [1, 2, 3, 4, 5]
    # The read contract still exposes event_type / payload / created_at.
    assert events[0]["event_type"] == "preflight_completed"
    assert events[0]["payload"] == {"step": 1}
    assert events[0]["created_at"]
    assert events[0]["actor"] == Actor.CANDIDATE.value
    assert events[0]["producer"] == "session_ingest"
    assert events[0]["trust_class"] == "client_observed"


def test_append_guard_reads_only_the_event_types_it_declares(client) -> None:
    session_id = _new_session()
    session_repository.append_events(session_id, [
        {"event_type": "preflight_completed", "payload": {"step": 1}},
        {"event_type": "notice_acknowledged", "payload": {"source": "test"}},
    ], producer="session_ingest")
    seen = []

    def append(step, **kwargs):
        session_repository.append_events(
            session_id, [{"event_type": "preflight_completed", "payload": {"step": step}}], producer="session_ingest",
            guard=lambda events: seen.append([event["event_type"] for event in events]), **kwargs,
        )

    append(2, guard_event_types=("notice_acknowledged",))
    append(3)

    assert seen == [["notice_acknowledged"], ["preflight_completed", "notice_acknowledged", "preflight_completed"]]


def test_positions_are_isolated_per_session(client) -> None:
    first = _new_session("candidate_one")
    second = _new_session("candidate_two")
    session_repository.append_events(
        first, [{"event_type": "preflight_completed", "payload": {}}], producer="session_ingest"
    )
    session_repository.append_events(
        second, [{"event_type": "preflight_completed", "payload": {}}], producer="session_ingest"
    )
    assert session_repository.list_events(first)[0]["stream_position"] == 1
    assert session_repository.list_events(second)[0]["stream_position"] == 1


# --- Idempotency -----------------------------------------------------------


def test_retry_same_producer_event_id_same_payload_is_noop(client) -> None:
    session_id = _new_session()
    event = {
        "event_type": "preflight_completed",
        "payload": {"row_count": 7},
        "producer_event_id": "retry-key-1",
    }
    first = session_repository.append_events(session_id, [event], producer="session_ingest")
    second = session_repository.append_events(session_id, [dict(event)], producer="session_ingest")

    assert first == 1
    assert second == 0  # idempotent retry accepts nothing new
    events = session_repository.list_events(session_id)
    assert len(events) == 1
    assert events[0]["stream_position"] == 1


def test_retry_same_producer_event_id_different_payload_conflicts(client) -> None:
    session_id = _new_session()
    session_repository.append_events(
        session_id,
        [{"event_type": "preflight_completed", "payload": {"row_count": 1}, "producer_event_id": "k"}],
        producer="session_ingest",
    )
    with pytest.raises(EventStreamConflict):
        session_repository.append_events(
            session_id,
            [{"event_type": "preflight_completed", "payload": {"row_count": 2}, "producer_event_id": "k"}],
            producer="session_ingest",
        )


def test_batch_append_is_atomic_on_conflict(client) -> None:
    session_id = _new_session()
    session_repository.append_events(
        session_id,
        [{"event_type": "preflight_completed", "payload": {}, "producer_event_id": "a"}],
        producer="session_ingest",
    )
    # The second event in this batch conflicts; the first must not persist.
    with pytest.raises(EventStreamConflict):
        session_repository.append_events(
            session_id,
            [
                {"event_type": "preflight_completed", "payload": {"row_count": 9}, "producer_event_id": "fresh"},
                {"event_type": "preflight_completed", "payload": {"changed": True}, "producer_event_id": "a"},
            ],
            producer="session_ingest",
        )

    events = session_repository.list_events(session_id)
    assert [event["producer_event_id"] for event in events] == ["a"]
    assert [event["stream_position"] for event in events] == [1]


def test_content_write_failure_rolls_back_served_event(client):
    session_id = _new_session()
    before = session_repository.list_events(session_id)

    def fail_content_write(db):
        raise RuntimeError("retention_write_failed")

    with pytest.raises(RuntimeError, match="retention_write_failed"):
        session_repository.append_events(session_id, [{"event_type": "feedback_instance_served", "payload": {}}],
            producer="session_lifecycle", on_insert=fail_content_write)
    assert session_repository.list_events(session_id) == before


@pytest.mark.parametrize("markers,expected", [
    ([], None),
    ([("assistant_turn_cancelled", "message", None)], "cancelled"),
    ([("assistant_turn_cancelled", "wrong", None)], "assistant_turn_state_malformed"),
    ([("assistant_turn_cancelled", None, None)], "assistant_turn_state_malformed"),
    ([("assistant_turn_cancelled", "message", None)] * 2, "assistant_turn_state_malformed"),
    ([("assistant_turn_failed", "message", "assistant_turn_orphaned")], "assistant_turn_orphaned"),
    ([("assistant_turn_failed", "message", "candidate_workspace_mutation_closed")], "candidate_workspace_mutation_closed"),
    ([("assistant_turn_failed", "message", "unrelated_failure")], None),
    ([("assistant_turn_failed", "message", "assistant_turn_orphaned"),
      ("assistant_turn_cancelled", "message", None)], "cancelled"),
])
def test_cancel_query_preserves_marker_semantics(markers, expected):
    engine = create_engine("sqlite://")
    EventLogModel.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    events = SQLEventMap(session_factory=factory)
    assert events.assistant_turn_stop_state("session", turn_id="turn", request_message_id="message") is None
    with factory() as db:
        for index, (kind, message, error) in enumerate(markers):
            db.add(EventLogModel(
                id=str(uuid4()), tenant_id="tenant_a", session_id="session", event_type=kind,
                payload={"assistant_turn_id": "turn", "request_message_id": message, "error_code": error},
                stream_position=index + 1, occurred_at=datetime.now(timezone.utc), created_at=datetime.now(timezone.utc),
                schema_version="1.0", actor="assistant", producer="assistant", trust_class="server_authoritative",
                producer_event_id=str(uuid4()),
            ))
        db.commit()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert events.assistant_turn_stop_state("session", turn_id="turn", request_message_id="message") == expected
        assert len(statements) == 1
        assert "EXISTS" in statements[0]
        assert not statements[0].startswith("SELECT event_logs.id,")
        assert events.assistant_turn_stop_state("other-session", turn_id="turn", request_message_id="message") is None
        assert events.assistant_turn_stop_state("session", turn_id="other-turn", request_message_id="message") is None
    finally:
        engine.dispose()
