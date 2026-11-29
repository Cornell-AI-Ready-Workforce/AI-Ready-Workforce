"""The browser evidence readback checks a steps_v1 score against the packet it rebuilds from the raw research export.

Synthetic data only. The steps fixture of test_steps_score_job builds the session; the smoke transport scores it.
"""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.events.registry import EVENT_DEFINITIONS
from app.models.events import EventLogModel
from app.repositories.runtime import session_repository
from app.services import score_job, steps_scoring, steps_transport
from app.services.export_serialization import served_score_rows
from research_export_helpers import export_job
from test_score_results_columns import running_job
from test_steps_score_job import steps  # noqa: F401
from test_steps_smoke_scoring import on_job_thread

SUPPORT = Path(__file__).resolve().parents[2] / "app/tests/support"
CHOICE = {"question": "Who reads the plan?", "text": "Staff", "optionId": "o1", "description": "The whole team"}


@pytest.fixture
def scored(steps, client, admin_headers, monkeypatch, tmp_path):  # noqa: F811
    """The readback module, the raw ZIP rows, the served score row and the id of a smoke-scored Task 1."""
    monkeypatch.syspath_prepend(str(SUPPORT))
    spec = importlib.util.spec_from_file_location("evidence_readback", SUPPORT / "evidence_readback.py")
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    pair = steps()
    # The steps fixture writes every event as candidate_workspace; the raw reader checks the registry producers.
    with SessionLocal.begin() as db:
        for event in db.query(EventLogModel).filter(EventLogModel.session_id.in_([str(pair["t1"]), str(pair["t2"])])):
            event.producer = min(EVENT_DEFINITIONS[event.event_type].allowed_producers)
    monkeypatch.setattr(steps_scoring, "open_steps_transport", steps_transport.open_steps_transport)
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    job = running_job(session_repository.get_session(pair["t1"]))
    on_job_thread(lambda: score_job._handle_score_session(job))
    monkeypatch.setattr(get_settings(), "object_storage_backend", "local")
    monkeypatch.setattr(get_settings(), "object_storage_local_root", str(tmp_path))
    base, sid = f"/v1/assessment-runs/{pair['run']}/research-export", str(pair["t1"])
    (_, raw), (manifest, derived) = (
        reader.archive_records(export_job(client, f"{base}/{kind}", headers=admin_headers), kind, pair["run"], "tenant_a")
        for kind in ("raw", "derived")
    )
    score, = served_score_rows(reader.own_rows(derived, "scores", sid), manifest, reader.EvidenceFailure)
    return reader, raw, score, sid


def journey(reader, raw, sid, *, view="preview", starter="starting_suggestion", picked="o1", asked=CHOICE["question"],
            ai_after_view=False):
    """raw with a starter prompt, an answered AI question and, with view, a view (in that mode) of the final plan after
    the AI change.
    With ai_after_view, the AI changes the plan again after that view and the submission keeps the viewed revision.

    The added rows copy the columns of the exported rows and go before the submission in the stream.
    """
    raw = copy.deepcopy(raw)
    events = sorted(reader.own_rows(raw, "events", sid), key=lambda event: event["stream_position"])
    messages = reader.own_rows(raw, "workspace_messages", sid)
    for message in messages:
        appended = next(event for event in events if event["payload"].get("message_id") == message["message_id"])
        appended["payload"].update(role=message["role"], seq=message["seq"])
    at = next(index for index, event in enumerate(events) if event["event_type"] == "session_submitted")
    submitted, template, added_events = events[at], events[at - 1], []
    link = submitted["payload"]["workspace_deliverables"][0]
    final = next(row for row in raw["artifact_revisions"] if row["revision_id"] == link["revision_id"])
    link["content_hash"] = final["content_hash"]
    options = [{"id": "o1", "label": "Staff", "description": "The whole team"},
               {"id": "o2", "label": "Board", "description": "The board only"}]
    added = [
        ("starter", "candidate", "Summarise the request.", {"interaction_type": starter}),
        ("question", "assistant", asked, {"question": {"options": options}}),
        ("answer", "candidate", "Staff", {"interaction_type": "question_answer", "question_message_id": f"{sid}-question",
                                          "selected_option_id": picked}),
    ]
    for seq, (key, role, body, metadata) in enumerate(added, len(messages) + 1):
        raw["workspace_messages"].append({**messages[0], "message_id": f"{sid}-{key}", "role": role, "body": body,
                                          "metadata": metadata, "seq": seq, "created_by_actor": role})
        added_events.append({**template, "id": f"{sid}-{key}-event", "actor": role, "event_type": "workspace_message_appended",
                             "payload": {"message_id": f"{sid}-{key}", "role": role, "seq": seq}})
    if view:
        added_events.append({**template, "id": f"{sid}-view", "actor": "candidate", "event_type": "workspace_artifact_viewed",
                             "payload": {"artifact_id": link["artifact_id"], "revision_id": link["revision_id"],
                                         "view_mode": view}})
    if ai_after_view:
        changeset_id, revision_id = str(uuid4()), str(uuid4())
        changeset = next(row for row in raw["changesets"] if row["changeset_id"] == final["created_from_changeset_id"])
        raw["changesets"].append({**changeset, "changeset_id": changeset_id})
        raw["artifact_revisions"].append({**final, "revision_id": revision_id, "parent_revision_id": final["revision_id"],
                                          "revision_number": final["revision_number"] + 1, "content": "Plan\nHall",
                                          "created_from_changeset_id": changeset_id})
        added_events.append({**template, "id": f"{sid}-c2-event", "actor": "system", "event_type": "changeset_applied",
                             "payload": {"changeset_id": changeset_id, "status": "applied",
                                         "revisions": [{"revision_id": revision_id, "artifact_id": link["artifact_id"]}]}})
    for later in events[at:]:
        later["stream_position"] += len(added_events)
    for position, event in enumerate(added_events, submitted["stream_position"] - len(added_events)):
        raw["events"].append({**event, "stream_position": position})
    return raw


def test_the_readback_rebuilds_the_scored_packet_and_takes_no_smoke_scoring_call(scored):
    from app.services.steps_smoke_transport import SMOKE_ROUTE

    reader, raw, score, sid = scored
    assert score["session_record"]["pins"]["model_route"] == SMOKE_ROUTE
    packet, reads = reader.steps_packet(raw, sid, score)
    final, = packet["final"]
    assert packet["session_id"] == sid and reads == {final["revision_uuid"]: []}
    events = reader.own_rows(raw, "events", sid)
    assert reader.verify_models([], [], {}, events, [], {}, None, True) == (0, 0)
    with pytest.raises(reader.EvidenceFailure, match="^Smoke steps scoring recorded model calls$"):
        reader.verify_models([{"score_run_id": "run"}], [], {}, events, [], {}, None, True)


def test_the_readback_refuses_a_changed_export_record_or_level_and_a_task2(scored):
    reader, raw, score, sid = scored
    changed = copy.deepcopy(raw)
    final = next(row for row in reader.own_rows(changed, "artifact_revisions", sid)
                 if row["creation_reason"] == "changeset_apply")
    final["content"] += "\nEdited after scoring"
    with pytest.raises(reader.EvidenceFailure, match="packet hash differs from the exported raw records"):
        reader.steps_packet(changed, sid, score)
    record = copy.deepcopy(score)
    dimension = record["session_record"]["dimensions"]["delegation"]
    dimension["level"] = dimension["level"] % 5 + 1
    with pytest.raises(reader.EvidenceFailure, match="levels differ from their entry hash"):
        reader.steps_packet(raw, sid, record)
    task2 = copy.deepcopy(raw)
    reader.own_rows(task2, "participants", sid)[0]["attempt_index"] = 2
    with pytest.raises(reader.EvidenceFailure, match="Task 1 packets only"):
        reader.steps_packet(task2, sid, score)


def test_final_views_starter_prompts_and_choices_are_read_from_the_rebuilt_packet(scored):
    from steps_packet_readback import task1_packet

    reader, raw, score, sid = scored
    participant = reader.own_rows(raw, "participants", sid)[0]["id"]

    def check(packet_rows, reads=None, final=None, **changes):
        """The readback checks of the browser journey rows against the packet of packet_rows; final edits its finals."""
        _, packet, final_reads = task1_packet(packet_rows, sid, participant, score["session_record"])
        packet["final"] = [final(entry) for entry in packet["final"] if final(entry)] if final else packet["final"]
        rows = {name: reader.own_rows(journey(reader, raw, sid), name, sid)
                for name in ("events", "workspace_messages", "artifact_revisions", "artifacts")}
        options = {"expectStarterPrompt": True, "expectFinalView": True, "expectedChoice": CHOICE,
                   "expectedSubmittedText": "Hall", **changes}
        reader.verify_messages(rows["workspace_messages"], rows["events"], packet["trace"], options)
        return reader.verify_submission(rows["events"], rows["artifact_revisions"], rows["artifacts"], packet,
                                        final_reads if reads is None else reads, options)

    assert check(journey(reader, raw, sid)) == check(journey(reader, raw, sid, view="source")) == 1
    for omitted in (journey(reader, raw, sid, view=None), journey(reader, raw, sid, view="history"),
                    journey(reader, raw, sid, ai_after_view=True)):
        with pytest.raises(reader.EvidenceFailure, match="omitted the browser view of a submitted revision"):
            check(omitted)
    with pytest.raises(reader.EvidenceFailure, match="final-read fact did not count the final browser views"):
        check(journey(reader, raw, sid), reads={"revision": []})
    with pytest.raises(reader.EvidenceFailure, match="lost the starter prompt label"):
        check(journey(reader, raw, sid, starter=None))
    with pytest.raises(reader.EvidenceFailure, match="lost the clicked decision attribution"):
        check(journey(reader, raw, sid, picked="o2"))
    with pytest.raises(reader.EvidenceFailure, match="lost the clicked decision attribution"):
        check(journey(reader, raw, sid, asked="Who signs the plan?"))
    with pytest.raises(reader.EvidenceFailure, match="used another submission revision"):
        check(journey(reader, raw, sid), final=lambda entry: None)
    with pytest.raises(reader.EvidenceFailure, match="lost the submitted live edit"):
        check(journey(reader, raw, sid), final=lambda entry: {**entry, "body": entry["body"].replace("Hall", "Room")})
