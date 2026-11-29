from copy import deepcopy

import pytest

from app.events import SCHEMA_VERSION
from app.events.scoring_evidence import scoring_evidence_projection
from app.projections.scoring_input import scoring_events
from app.projections.stream import StreamSlice
from app.services.scoring import _candidate_ask_text, _event_trace_for_prompt


def _stream(*, payload=None, messages=None, role="candidate"):
    event = {
        "event_type": "workspace_message_appended",
        "schema_version": SCHEMA_VERSION,
        "trust_class": "server_authoritative",
        "producer": {
            "candidate": "candidate_workspace",
            "assistant": "assistant",
            "system": "candidate_workspace_system",
        }[role],
        "actor": role,
        "stream_position": 1,
        "payload": {"message_id": "message-1", "role": role, "seq": 1, **(payload or {})},
    }
    return StreamSlice(
        session_id="session-1",
        tenant_id="tenant-1",
        events=[event],
        messages=messages
        if messages is not None
        else [
            {"message_id": "message-1", "role": "candidate", "body": "Check the room capacity."},
        ],
        artifact_revisions=[],
        change_sets=[],
        llm_call_records=[],
    )


def test_candidate_body_is_added_without_mutating_stream():
    stream = _stream()
    before = deepcopy(stream)
    events = scoring_events(stream, {"raw_content_opt_in": True})
    assert events[0]["payload"]["body"] == "Check the room capacity."
    assert stream == before
    assert events[0] is not stream.events[0]
    assert events[0]["payload"] is not stream.events[0]["payload"]


@pytest.mark.parametrize("length", [3500, 4000, 4500])
def test_candidate_body_matches_live_capture_limit(length):
    body = "é" * length
    stream = _stream(messages=[{"message_id": "message-1", "role": "candidate", "body": body}])
    events = scoring_events(stream, {"raw_content_opt_in": True})
    assert events[0]["payload"]["body"] == body[:4000]
    assert events[0]["payload"].get("body_truncated") is (True if length > 4000 else None)
    assert _event_trace_for_prompt(events)[0]["payload"]["body"] == body[:4000]
    assert stream.messages[0]["body"] == body


@pytest.mark.parametrize(
    "policy", [None, {}, {"raw_content_opt_in": False}, {"raw_content_opt_in": 1}, {"raw_content_opt_in": "true"}]
)
def test_body_merge_requires_boolean_opt_in(policy):
    stream = _stream()
    assert scoring_events(stream, policy) == scoring_evidence_projection(stream.events)
    assert "body" not in stream.events[0]["payload"]


def test_existing_event_body_is_never_overwritten():
    stream = _stream(payload={"body": "Original captured ask."})
    assert scoring_events(stream, {"raw_content_opt_in": True}) == stream.events


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"message_id": "other-message", "role": "candidate", "body": "Unrelated ask."}],
        [{"message_id": "message-1", "role": "assistant", "body": "Assistant text."}],
        [{"message_id": "message-1", "role": "candidate"}],
        [{"message_id": "message-1", "role": "candidate", "body": ""}],
        [{"message_id": "message-1", "role": "candidate", "body": None}],
        [{"message_id": "message-1", "role": "candidate", "body": 123}],
    ],
)
def test_unavailable_candidate_body_leaves_event_unchanged(messages):
    stream = _stream(messages=messages)
    assert scoring_events(stream, {"raw_content_opt_in": True}) == stream.events


@pytest.mark.parametrize("role", ["assistant", "system"])
def test_other_role_appends_never_receive_candidate_bodies(role):
    stream = _stream(role=role)
    assert scoring_events(stream, {"raw_content_opt_in": True}) == stream.events


@pytest.mark.parametrize("body", ["", None, 123])
def test_empty_or_non_string_event_body_can_be_filled(body):
    events = scoring_events(_stream(payload={"body": body}), {"raw_content_opt_in": True})
    assert events[0]["payload"]["body"] == "Check the room capacity."


def test_projection_order_and_other_events_are_preserved():
    stream = _stream()
    turn = {
        **stream.events[0],
        "event_type": "assistant_turn_started",
        "stream_position": 2,
        "actor": "assistant",
        "producer": "assistant",
        "payload": {"request_message_id": "message-1"},
    }
    rejected = {**stream.events[0], "trust_class": "client_observed", "stream_position": 3}
    later = {**stream.events[0], "stream_position": 4, "payload": {"role": "candidate", "message_id": "missing"}}
    stream.events.extend([turn, rejected, later])
    before = deepcopy(stream)
    events = scoring_events(stream, {"raw_content_opt_in": True})
    assert [event["stream_position"] for event in events] == [1, 2, 4]
    assert len(events) == len(scoring_evidence_projection(stream.events))
    assert events[1:] == [turn, later]
    assert stream == before


def test_unanswered_candidate_ask_becomes_visible_to_scoring_trace():
    stream = _stream()
    before_trace = _event_trace_for_prompt(scoring_evidence_projection(stream.events))
    assert not any(_candidate_ask_text(event).strip() for event in before_trace)
    after_trace = _event_trace_for_prompt(scoring_events(stream, {"raw_content_opt_in": True}))
    assert any(_candidate_ask_text(event).strip() for event in after_trace)
    assert all(event["event_type"] != "assistant_message" for event in after_trace)


@pytest.mark.parametrize("content", ["Corrected room capacity: 18. " * 400, {"body": "Corrected room capacity: 18."}], ids=["bounded-text", "structured-content"])
def test_candidate_revision_content_reaches_trace_with_length_guard(content):
    import json

    stream = _stream()
    stream.events[:] = [{**stream.events[0], "event_type": "artifact_revision_saved", "payload": {
        "artifact_id": "artifact-1", "revision_id": "revision-2",
        "created_by_actor": "candidate", "creation_reason": "candidate_save",
        **{f"metadata_{index}": index for index in range(12)},
    }}]
    stream.artifact_revisions[:] = [{"revision_id": "revision-2", "artifact_id": "artifact-1",
                                  "created_by_actor": "candidate", "content": content,
                                  "metadata": {"path": "outputs/Working Session Plan"}}]
    before = deepcopy(stream)
    trace = _event_trace_for_prompt(scoring_events(stream, {"raw_content_opt_in": True}))
    body = trace[0]["payload"]["revision_body"]
    expected = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, sort_keys=True)
    assert body == expected[:8000]
    assert trace[0]["payload"]["revision_body_truncated"] is (len(expected) > 8000)
    assert trace[0]["payload"]["artifact_path"] == "outputs/Working Session Plan"
    assert stream == before
    assert "revision_body" not in scoring_events(stream, {"raw_content_opt_in": False})[0]["payload"]
    assert scoring_events(stream, {"raw_content_opt_in": False})[0]["payload"]["artifact_path"] == "outputs/Working Session Plan"
    stream.artifact_revisions[0]["created_by_actor"] = "assistant"
    assert "revision_body" not in scoring_events(stream, {"raw_content_opt_in": True})[0]["payload"]
    assert "artifact_path" not in scoring_events(stream, {"raw_content_opt_in": True})[0]["payload"]


def test_revision_diff_and_changeset_operations_project_from_existing_stream():
    stream = _stream()
    stream.events[:] = [{**stream.events[0], 'event_type': 'artifact_revision_saved',
                      'payload': {'artifact_id': 'plan', 'revision_id': 'r2', 'actor_type': 'candidate'}},
                     {**stream.events[0], 'event_type': 'changeset_denied', 'payload': {'changeset_id': 'c1'}}]
    stream.artifact_revisions[:] = [
        {'revision_id': 'r1', 'artifact_id': 'plan', 'created_by_actor': 'assistant', 'created_at': '2026-09-17T10:00:00Z', 'content': 'Licence 2 reserved.', 'metadata': {'path': 'outputs/plan'}},
        {'revision_id': 'r2', 'artifact_id': 'plan', 'created_by_actor': 'candidate', 'created_at': '2026-09-17T10:01:00Z', 'content': 'Licence 2 pending.', 'metadata': {'path': 'outputs/plan'}},
    ]
    stream.change_sets[:] = [{'changeset_id': 'c1', 'operations': [{'target_artifact_id': 'plan', 'operation_payload': {'content': 'Captioning booked.'}}]}]
    projected = scoring_events(stream, {'raw_content_opt_in': True})
    assert projected[0]['payload']['prior_revision_body'] == 'Licence 2 reserved.'
    assert projected[1]['payload']['operations'] == stream.change_sets[0]['operations']
    assert projected[1]['payload']['artifact_paths'] == ['outputs/plan']
    hidden = scoring_events(stream, {'raw_content_opt_in': False})
    assert 'prior_revision_body' not in hidden[0]['payload']
    assert 'operations' not in hidden[1]['payload']
