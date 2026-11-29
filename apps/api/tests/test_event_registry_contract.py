from __future__ import annotations

import pytest

from app.events.registry import EVENT_DEFINITIONS, PRODUCERS, build_stream_events
from app.events.scoring_evidence import SCORING_EVIDENCE_RULES
from scripts.check_event_registry_contract import (
    event_registry_contract_violations,
    production_event_sites,
)


def test_registered_events_have_closed_authority_and_privacy_contracts() -> None:
    assert EVENT_DEFINITIONS
    for event_type, definition in EVENT_DEFINITIONS.items():
        assert definition.event_type == event_type
        assert definition.allowed_producers
        assert definition.allowed_producers <= PRODUCERS.keys()
        assert definition.privacy_class in {
            "metadata",
            "content_reference",
            "legacy_embedded_content",
        }


def test_artifact_open_trigger_rejects_unknown_values():
    import pytest
    from app.events.envelope import EventValidationError
    from app.events.registry import build_stream_events

    with pytest.raises(EventValidationError):
        build_stream_events([{"event_type": "workspace_artifact_opened", "payload": {"trigger": "other"}}], producer="candidate_workspace")


@pytest.mark.parametrize('view_mode', ['preview', 'source', 'history', 'invalid'])
def test_artifact_view_event_has_candidate_authority_and_valid_mode(view_mode):
    from dataclasses import asdict
    from app.events.envelope import EventValidationError
    from app.events.scoring_evidence import scoring_evidence_projection

    event = {'event_type': 'workspace_artifact_viewed', 'payload': {'artifact_id': 'a', 'revision_id': 'r',
             'revision_number': 1, 'view_mode': view_mode, 'content_hash': 'hash'}}
    if view_mode == 'invalid':
        with pytest.raises(EventValidationError):
            build_stream_events([event], producer='candidate_workspace')
    else:
        rows = [asdict(row) for row in build_stream_events([event], producer='candidate_workspace')]
        assert scoring_evidence_projection(rows) == rows
        assert rows[0]['actor'] == 'candidate'
        with pytest.raises(EventValidationError):
            build_stream_events([event], producer='session_ingest')


def test_scoring_eligibility_matches_the_versioned_scoring_projection() -> None:
    registered_scoring_types = {
        event_type
        for event_type, definition in EVENT_DEFINITIONS.items()
        if definition.scoring_eligible
    }
    assert registered_scoring_types == SCORING_EVIDENCE_RULES.keys()
    for event_type, rule in SCORING_EVIDENCE_RULES.items():
        registered_pairs = {
            (producer, PRODUCERS[producer].actor.value)
            for producer in EVENT_DEFINITIONS[event_type].allowed_producers
        }
        assert registered_pairs == rule.producer_actors


def test_literal_production_append_sites_match_the_registry() -> None:
    assert production_event_sites()
    assert event_registry_contract_violations() == []


def test_raw_capable_assistant_outcomes_declare_legacy_embedded_content() -> None:
    assert EVENT_DEFINITIONS["assistant_message"].privacy_class == (
        "legacy_embedded_content"
    )
    assert EVENT_DEFINITIONS["assistant_blocked"].privacy_class == (
        "legacy_embedded_content"
    )
    assert EVENT_DEFINITIONS["assistant_turn_completed"].privacy_class == (
        "legacy_embedded_content"
    )


def test_feedback_instances_are_observations_not_scoring_evidence() -> None:
    from dataclasses import asdict
    from app.events.registry import build_stream_events
    from app.events.scoring_evidence import scoring_evidence_projection

    for event_type, producer, privacy in (
        ("feedback_instance_served", "session_lifecycle", "content_reference"),
        ("feedback_instance_displayed", "session_ingest", "metadata"),
    ):
        definition = EVENT_DEFINITIONS[event_type]
        assert definition.allowed_producers == frozenset({producer})
        assert definition.privacy_class == privacy
        assert definition.scoring_eligible is False
        events = build_stream_events([{"event_type": event_type, "payload": {}}], producer=producer)
        assert scoring_evidence_projection([asdict(event) for event in events]) == []


def test_feedback_chat_events_are_private_and_blind():
    import pytest
    from dataclasses import asdict
    from app.events.registry import build_stream_events
    from app.events.envelope import EventValidationError
    from app.services.scoring import _blind_task_events
    # A label flag is valid only with its full reference set, so it cannot use an empty payload.
    flag = {"message_id": "00000000-0000-4000-8000-000000000001", "move_id": "delegation.splits_work",
            "plan_item_id": None, "review_kind": "move_label"}
    kinds = {"feedback_chat_opened": {}, "feedback_chat_message_submitted": {}, "feedback_chat_reply_delivered": {},
             "feedback_chat_reply_failed": {}, "feedback_chat_closed": {}, "feedback_chat_label_flagged": flag}
    for kind, payload in kinds.items():
        assert EVENT_DEFINITIONS[kind].privacy_class == "content_reference"
        events = build_stream_events([{"event_type": kind, "payload": payload}], producer="session_lifecycle")
        assert _blind_task_events([asdict(event) for event in events]) == []
        with pytest.raises(EventValidationError):
            build_stream_events([{"event_type": kind, "payload": {"text": "private words"}}], producer="session_lifecycle")


def test_feedback_chat_failure_code_is_finite_metadata():
    import pytest
    from app.events.registry import build_stream_events
    from app.events.envelope import EventValidationError
    for code in ("timeout", "provider_error", "invalid_output", "filtered", "closed", "job_failed", "feedback_chat_bundle_unavailable"):
        events = build_stream_events([{"event_type": "feedback_chat_reply_failed", "payload": {"failure_code": code}}], producer="session_lifecycle")
        assert events[0].payload == {"failure_code": code}
    for code in ("private provider text", "unrequested_example", "example_failed"):
        with pytest.raises(EventValidationError):
            build_stream_events([{"event_type": "feedback_chat_reply_failed", "payload": {"failure_code": code}}], producer="session_lifecycle")


@pytest.mark.parametrize('event', ['feedback_chat_reply_delivered', 'feedback_chat_reply_failed'])
def test_chat_event_timing_and_omission_types(event):
    from app.events.registry import build_stream_events
    from app.events.envelope import EventValidationError
    payload = dict(queue_wait_ms=0, model_ms=123)
    if event.endswith('_delivered'):
        payload['example_omitted'] = False
    assert build_stream_events([dict(event_type=event, payload=payload)], producer='session_lifecycle')[0].payload == payload
    invalid = [dict(payload, **{key: value}) for key in ('queue_wait_ms', 'model_ms') for value in (-1, True, 1.5, '1')]
    invalid += [dict(payload, example_omitted=value) for value in (0, 'true', None)]
    if event.endswith('_failed'):
        invalid.append(dict(payload, example_omitted=True))
    for bad in invalid:
        with pytest.raises(EventValidationError):
            build_stream_events([dict(event_type=event, payload=bad)], producer='session_lifecycle')


def test_feedback_flag_and_delivered_move_references_are_blinded():
    from dataclasses import asdict
    from uuid import uuid4
    import pytest
    from app.events.registry import build_stream_events
    from app.events.envelope import EventValidationError
    from app.services.scoring import _blind_task_events
    flag = {"message_id": str(uuid4()), "move_id": "delegation.splits_work", "plan_item_id": None, "review_kind": "move_label"}
    rows = build_stream_events([
        {"event_type": "feedback_chat_label_flagged", "payload": flag},
        {"event_type": "feedback_chat_reply_delivered", "payload": {"move_ids": ["delegation.splits_work"]}},
    ], producer="session_lifecycle")
    assert _blind_task_events([asdict(row) for row in rows]) == []
    for payload in ({**flag, "text": "private"}, {**flag, "move_id": "unknown"}):
        with pytest.raises(EventValidationError):
            build_stream_events([{"event_type": "feedback_chat_label_flagged", "payload": payload}], producer="session_lifecycle")


@pytest.mark.parametrize("review_kind,move_id,plan_item_id,valid", [
    ("source_fact", None, "date", True), ("source_fact", "delegation.splits_work", None, True),
    ("move_label", None, "date", False), ("source_fact", "delegation.splits_work", "date", False),
    ("source_fact", None, None, False), ("unknown", "delegation.splits_work", None, False),
])
def test_feedback_flag_target_contract(review_kind, move_id, plan_item_id, valid):
    from app.events.envelope import EventValidationError
    from uuid import uuid4
    payload = dict(message_id=str(uuid4()), review_kind=review_kind, move_id=move_id, plan_item_id=plan_item_id)
    rows = [{"event_type": "feedback_chat_label_flagged", "payload": payload}]
    if valid:
        assert build_stream_events(rows, producer="session_lifecycle")[0].payload == payload
    else:
        with pytest.raises(EventValidationError):
            build_stream_events(rows, producer="session_lifecycle")
