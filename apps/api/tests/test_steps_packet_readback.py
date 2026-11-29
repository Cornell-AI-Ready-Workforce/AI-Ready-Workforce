"""The browser evidence readback rebuilds the served packet of a Task 1 that attached a protected source.

Synthetic rows only. score_session on the smoke transport gives the served packet; the readback
(apps/app/tests/support/steps_packet_readback.py) must rebuild the same bytes from the raw rows.
"""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from aiw_scoring.engine_api import check_facts, compile_unit, facts_overlay, final_reads, score_session
from aiw_scoring.engine_packet import TABLES, SessionRecords

from app.services.steps_smoke_transport import SmokeStepsTransport
from test_protected_unit_validation import protected_bundle

SUPPORT = Path(__file__).resolve().parents[2] / "app/tests/support"
SID = "00000000-0000-4000-8000-0000000000e1"
START = datetime(2026, 9, 10, 14, tzinfo=UTC)
ORDER = ["description", "delegation", "discernment", "diligence"]


def document(text):
    return dict(schema_version="document_v1", presentation_type="document", presentation={},
                blocks=[dict(block_id="b1", block_type="paragraph", text=text, marks=[], attributes={})])


def raw_rows(source_title, slot, *, attach):
    """One Task 1: the person opens the protected source, attaches it when attach, asks the AI, and submits."""
    events = []

    def event(kind, actor="system", **payload):
        events.append(dict(session_id=SID, stream_position=len(events), event_type=kind,
                           occurred_at=(START + timedelta(seconds=30 * len(events))).isoformat(),
                           actor=actor, payload=payload))

    revisions = [
        dict(session_id=SID, revision_id=f"00000000-0000-4000-8000-00000000000{n}", artifact_id=artifact,
             creation_reason=reason, content=document(text), parent_revision_id=None, revision_number=1,
             created_at=START.isoformat(), metadata={"content_mode": "document_v1"})
        for n, (artifact, reason, text) in enumerate(
            (("source", "system_seed", "Pre-employment status: cleared."), ("memo", "import", "Memo")), 1)
    ]
    event("session_started")
    event("workspace_artifact_opened", "candidate", trigger="candidate", artifact_id="source",
          title=source_title, revision_id=revisions[0]["revision_id"])
    if attach:
        event("workspace_source_attached", "candidate", artifact_id="source", message_id="m1")
    event("workspace_message_appended", message_id="m1")
    event("session_submitted", "candidate", source="candidate_submit",
          workspace_deliverables=[dict(deliverable_key=slot, artifact_id="memo",
                                       revision_id=revisions[1]["revision_id"])])
    brief = dict(title="Smoke", objective="Write the memo.", deliverables=[dict(key=slot, label="Memo")])
    return dict(
        sessions=[dict(id=SID, instrument_snapshot={}, policy={"cowork_brief": brief})],
        events=events,
        workspace_messages=[dict(session_id=SID, message_id="m1", role="candidate", metadata={},
                                 body="Draft the memo.")],
        artifacts=[dict(session_id=SID, artifact_id="source", title=source_title, status="source"),
                   dict(session_id=SID, artifact_id="memo", title="outputs/Memo", status="active")],
        artifact_revisions=revisions,
        changesets=[],
        workspace_context_items=[],
    )


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def blank_facts_label(unit):
    """Set the Task 1 facts version to "" and repin the sheet and its effective facts."""
    binding = json.loads(unit["files"][unit["binding"]])
    overlay = json.loads(unit["files"][binding["overlay"]["file"]])
    row = binding["facts"][0]
    sheet = json.loads(unit["files"][row["approved"]["file"]]) | {"version": ""}
    unit["files"][row["approved"]["file"]] = json.dumps(sheet)
    row["approved"]["sha256"] = sha(unit["files"][row["approved"]["file"]])
    row["effective_sha256"] = sha(json.dumps(overlay[str(row["task"])] | sheet, sort_keys=True))
    unit["files"][unit["binding"]] = json.dumps(binding)


def protected_unit(edit=None):
    """The resolved protected unit, its protected source title and its scoped deliverable slot."""
    unit = protected_bundle()["scoring"]
    if edit:
        edit(unit)
    resolved = compile_unit({path: text for path, text in unit["files"].items() if path != unit.get("wording")},
                            unit["rubric"], unit["binding"])
    effective = check_facts(resolved.rubric, 1, resolved.facts[1], facts_overlay(resolved.binding))
    entry, = effective["must_not_share"]
    title = next(row["title"] for row in effective["sources"] if row["id"] in entry["source_ids"])
    return resolved, effective, title, entry["deliverables"][0]


def records_of(raw):
    return SessionRecords(session_id=SID, task=1, person_key="person", sessions=raw["sessions"],
                          **{name: raw[name] for name in TABLES})


def served(records, resolved):
    return score_session(
        records, facts=resolved.facts[1], rubric=resolved.rubric, scenario_id=resolved.scenario_id,
        transport=SmokeStepsTransport("steps_judge"), model="smoke", reasoning_effort="high",
        dimension_order=ORDER, sleep=lambda _: None, budget=None, control=None, max_workers=1,
    )


@pytest.fixture
def readback(monkeypatch):
    monkeypatch.syspath_prepend(str(SUPPORT))
    import steps_packet_readback

    resolved, _, title, slot = protected_unit()
    monkeypatch.setattr(steps_packet_readback, "resolve_session_binding", lambda snapshot: resolved)
    return steps_packet_readback, resolved, title, slot


@pytest.mark.parametrize("attach", [False, True], ids=["no_attach", "protected_attach"])
def test_the_readback_rebuilds_the_served_packet_hash(readback, attach):
    module, resolved, title, slot = readback
    raw = raw_rows(title, slot, attach=attach)
    packet_text = served(records_of(raw), resolved).packet.text
    assert (f"Person added {title} to the chat" in packet_text) is attach
    text, packet, _ = module.task1_packet(raw, SID, "person", {"dimension_order": ORDER})
    assert sha(text) == sha(packet_text)
    assert packet["session_id"] == SID


def test_final_reads_still_reads_a_session_whose_facts_label_is_empty():
    """score_session refuses an empty facts label; final_reads (the feedback chat) read it on main."""
    resolved, effective, title, slot = protected_unit(blank_facts_label)
    assert effective["version"] == ""
    records = records_of(raw_rows(title, slot, attach=True))
    with pytest.raises(ValueError, match="^engine_score_facts_label_invalid$"):
        served(records, resolved)
    assert final_reads(records, facts=resolved.facts[1], rubric=resolved.rubric) == {}
