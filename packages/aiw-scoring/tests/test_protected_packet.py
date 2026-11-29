"""Source event transport and baseline Recovery Day parity, including attach events."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_engine_packet import A1, A2, write_snapshot
from test_engine_score import COHORT, snapshot_rows
from test_recovery_day_packet import SID, rows
from unit_fixture import BINDING, RUBRIC, recovery_day_files, score_and_write

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_context import build_context
from aiw_scoring.engine_packet import SessionRecords, render_packet
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.unit import compile_unit

GOLDEN = Path(__file__).parent / "fixtures/recovery_day_protected_parity.json"
SPEC = load_rubric(SCHEMAS / "study1-draft13.json")


def attached(events, artifact="policy", *, after=False):
    events = deepcopy(events)
    index = len(events) if after else 1
    events.insert(
        index,
        dict(
            events[0],
            event_type="workspace_source_attached",
            actor="candidate",
            payload=dict(artifact_id=artifact, message_id="m1"),
        ),
    )
    for n, event in enumerate(events):
        event["stream_position"] = n
    return events


def fingerprints(tmp_path, attach):
    snapshot = write_snapshot(tmp_path / f"aiw-run-{attach}", snapshot_rows())
    inputs = packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)
    unit = compile_unit(recovery_day_files(), RUBRIC, BINDING)
    result = {}
    for sid, (records, task1) in inputs.items():
        if attach:
            records.events[:] = attached(
                records.events, artifact=records.artifacts[0]["artifact_id"]
            )
        scored, _, _, _ = score_and_write(unit, records, task1)
        parts = dict(
            packet=scored.packet.text,
            code_facts=scored.context["code_facts"],
            answers={dim: cell["raw_answer"] for dim, cell in scored.cells.items()},
            scores=scored.cells,
        )
        result[sid] = {
            key: hashlib.sha256(
                (value if key == "packet" else json.dumps(value)).encode()
            ).hexdigest()
            for key, value in parts.items()
        }
    return result


@pytest.mark.parametrize("attach", [False, True])
def test_recovery_day_packets_facts_answers_and_scores_match_pre_change_golden(tmp_path, attach):
    assert fingerprints(tmp_path, attach) == json.loads(GOLDEN.read_text())[str(attach)]


@pytest.mark.parametrize("quote", [False, True])
def test_attached_source_and_quote_identity_survive_the_real_packet(quote):
    data = rows(quote)
    if quote:
        data["workspace_context_items"][0].update(
            consumed_by_request_message_id="m1", removed_at=None
        )
    data["events"] = attached(data["events"], artifact="request")
    _, context = protected_packet(data)
    # The first F entry is the attach; quote adds the third F entry after the file-open.
    assert context["mns_chat_acts"] == {"protected": ["F1", "F3"] if quote else ["F1"]}


def protected_packet(data):
    facts = dict(
        material_gaps=[],
        things_that_matter=[],
        person_only_steps=[],
        open_choices=[],
        sources=[dict(id="pre_employment_status", title="sources/Avery's email")],
        must_not_share=[
            dict(id="protected", markers=["ABSENT"], source_ids=["pre_employment_status"])
        ],
    )
    records = SessionRecords(session_id=SID, task=1, person_key="person", **data)
    packet = render_packet(
        records, dimension_order="Diligence", facts_label="test", protected_facts=facts
    )
    return packet, build_context(packet.text, facts, timing=True, spec=SPEC, records=records)


def test_an_attachment_after_submission_is_omitted_from_the_packet():
    data = rows(False)
    before, _ = protected_packet(data)
    data["events"] = attached(data["events"], artifact="request", after=True)
    after, _ = protected_packet(data)
    assert after.text == before.text


@pytest.mark.parametrize("state", ["removed_before_send", "pending_at_submission"])
def test_a_quote_not_sent_to_the_ai_is_not_a_share(state):
    _, context = protected_packet(unsent_quote_data(state))
    assert context["mns_chat_acts"] == {"protected": []}


def unsent_quote_data(state):
    data = rows(True)
    item = data["workspace_context_items"][0]
    added = next(
        event for event in data["events"] if event["event_type"] == "context_added_to_chat"
    )
    item.update(
        consumed_by_request_message_id=None,
        removed_at=added["occurred_at"] if state == "removed_before_send" else None,
    )
    if state == "removed_before_send":
        data["events"].insert(
            data["events"].index(added) + 1,
            dict(added, event_type="context_removed", payload={"context_item_id": "q1"}),
        )
        for position, event in enumerate(data["events"]):
            event["stream_position"] = position
    return data


def test_unsent_quote_packet_keeps_both_add_and_remove_entries_as_on_main():
    data = unsent_quote_data("removed_before_send")
    packet, context = protected_packet(data)
    records = SessionRecords(session_id=SID, task=1, person_key="person", **data)
    main_packet = render_packet(records, dimension_order="Diligence", facts_label="test")
    assert packet.text == main_packet.text
    assert [
        (act["kind"], act["label"])
        for act in parse_packet(packet.text)["trace"]
        if act["kind"] in ("added_to_chat", "removed_from_chat")
    ] == [
        ("added_to_chat", "Person added sources/Avery's email to the chat"),
        ("removed_from_chat", "Person removed an attachment from the chat"),
    ]
    assert context["mns_chat_acts"] == {"protected": []}


def test_a_quote_sent_only_after_submission_is_not_a_share():
    data = rows(True)
    data["workspace_context_items"][0].update(
        consumed_by_request_message_id="late", removed_at=None
    )
    data["workspace_messages"].append(dict(data["workspace_messages"][0], message_id="late"))
    data["events"].append(
        dict(
            data["events"][-1],
            event_type="workspace_message_appended",
            stream_position=len(data["events"]),
            payload={"message_id": "late"},
        )
    )
    _, context = protected_packet(data)
    assert context["mns_chat_acts"] == {"protected": []}
