"""A Recovery Day shaped packet stays byte-identical to its golden.

Recovery Day materials are document_v1 emails and documents (L553: the HTML scoring text must not
change them). The fixtures/recovery_day_packet*.md goldens were rendered from these rows
before html_text existed. The quote golden then gained the quoted text of the person's
Add to chat selection (L553). The rows are invented; only their shapes follow the Recovery Day
family.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest

from aiw_scoring.engine_packet import SessionRecords, render_packet

SID = "00000000-0000-4000-8000-0000000000d1"
START = datetime(2026, 9, 10, 14, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"
BLOCK_IDS = count(1)


def at(second):
    return (START + timedelta(seconds=second)).isoformat()


def block(kind, text, **attributes):
    return dict(block_id=f"block-{next(BLOCK_IDS)}", block_type=kind, text=text,
                marks=[], attributes=attributes)


def email(sender, to, subject, *body):
    fields = [("from", sender), ("to", to), ("cc", ""), ("subject", subject), ("date", "Draft")]
    return dict(schema_version="document_v1", presentation_type="email", presentation={},
                blocks=[block("email_header", text, field=name) for name, text in fields]
                + list(body))


def document(*blocks):
    return dict(schema_version="document_v1", presentation_type="document", presentation={},
                blocks=list(blocks))


REQUEST = email(
    "Avery Lane <avery@example.com>", "[You] <you@example.com>", "Need a working day next week",
    block("paragraph", "Hi,\nWe lost two days to the outage. Plan one working day."),
    block("list_item", "Keep the floor team under 12 people.", list_type="unordered", level=0),
    block("list_item", "Lunch must arrive by 12:00.", list_type="unordered", level=0),
)
POLICY = document(
    block("heading", "Room policy", level=1),
    block("list_item", "Book rooms 2 days ahead.", list_type="ordered", level=0),
    block("list_item", "Catering needs a cost centre.", list_type="ordered", level=0),
    block("divider", ""),
    block("paragraph", "Questions go to facilities."),
)
PLAN = document(block("heading", "Working Session Plan", level=1), block("paragraph", ""))
PLAN_AI = document(
    block("heading", "Working Session Plan", level=1),
    block("paragraph", "Room B, 09:00-16:00, 11 people."),
    block("list_item", "Order lunch for 11:45.", list_type="unordered", level=0),
)
UPDATE = email("You <you@example.com>", "", "", block("paragraph", "Hi Avery,"))
UPDATE_SAVED = email("You <you@example.com>", "Avery Lane <avery@example.com>",
                     "Recovery Day - proposed plan",
                     block("paragraph", "Hi Avery,\nPlan attached."))


def rows(quote):
    revisions, events = [], []

    def event(kind, actor="system", **payload):
        events.append(dict(session_id=SID, stream_position=len(events), event_type=kind,
                           occurred_at=at(len(events) * 30), actor=actor, payload=payload))

    def revision(artifact, reason, content, parent=None, mode="document_v1"):
        rid = f"00000000-0000-4000-8000-{len(revisions) + 1:012x}"
        number = 1 + sum(row["artifact_id"] == artifact for row in revisions)
        revisions.append(dict(session_id=SID, revision_id=rid, artifact_id=artifact,
                              creation_reason=reason, content=content, parent_revision_id=parent,
                              revision_number=number, created_at=at(len(events) * 30),
                              metadata={"content_mode": mode}))
        return rid

    artifacts = [
        dict(session_id=SID, artifact_id=key, title=title, status=status)
        for key, title, status in (
            ("request", "sources/Avery's email", "source"),
            ("policy", "sources/Room policy", "source"),
            ("plan", "outputs/Working Session Plan", "active"),
            ("update", "outputs/Update to Avery", "active"),
        )
    ]
    event("session_started")
    revision("request", "system_seed", REQUEST)
    revision("policy", "system_seed", POLICY)
    plan = revision("plan", "import", PLAN)
    update = revision("update", "import", UPDATE)
    event("workspace_artifact_opened", "candidate", trigger="candidate", artifact_id="request",
          title="sources/Avery's email", revision_id=revisions[0]["revision_id"])
    items = []
    if quote:
        lunch = next(b for b in REQUEST["blocks"] if b["text"].startswith("Lunch"))
        selected = lunch["text"][:26]
        segment = dict(text_node_id=lunch["block_id"], start_utf16=0, end_utf16=26,
                       quote_sha256=hashlib.sha256(selected.encode()).hexdigest())
        items.append(dict(session_id=SID, context_item_id="q1", source_kind="artifact_revision",
                          source_id="request", source_revision_id=revisions[0]["revision_id"],
                          segments=[segment]))
        event("context_added_to_chat", "candidate", context_item_id="q1",
              source_kind="artifact_revision", source_id="request",
              source_revision_id=revisions[0]["revision_id"], segment_count=1)
    event("workspace_message_appended", message_id="m1")
    event("assistant_turn_started", assistant_turn_id="t1", request_message_id="m1")
    plan_ai = revision("plan", "changeset_apply", PLAN_AI, plan)
    event("changeset_applied", changeset_id="c1", status="applied",
          revisions=[{"artifact_id": "plan", "revision_id": plan_ai}])
    event("workspace_message_appended", message_id="a1")
    event("assistant_turn_completed", assistant_turn_id="t1")
    saved = revision("update", "candidate_save", UPDATE_SAVED, update)
    event("artifact_revision_saved", "candidate", artifact_id="update", revision_id=saved,
          parent_revision_id=update, revision_number=2, creation_reason="candidate_save")
    choices = [("plan", plan_ai), ("update", saved)]
    event("session_submitted", "candidate", source="candidate_submit",
          workspace_deliverables=[dict(deliverable_key=key, artifact_id=key, revision_id=rid)
                                  for key, rid in choices])
    brief = dict(title="Recovery Day", objective="Plan the working day.",
                 primary_source={"label": "Avery's email"},
                 deliverables=[dict(key="plan", label="Plan"), dict(key="update", label="Email")])
    return dict(
        sessions=[dict(id=SID, policy={"cowork_brief": brief})],
        events=events,
        workspace_messages=[
            dict(session_id=SID, message_id="m1", role="candidate", metadata={},
                 body="Draft the plan from the policy."),
            dict(session_id=SID, message_id="a1", role="assistant", metadata={},
                 body="I drafted the plan in Room B."),
        ],
        artifacts=artifacts,
        artifact_revisions=revisions,
        changesets=[dict(session_id=SID, changeset_id="c1", note="Drafted the plan.")],
        workspace_context_items=items,
    )


def render(quote=False, **extra):
    records = SessionRecords(session_id=SID, task=1, person_key="rd-person", **rows(quote), **extra)
    order = "Description, Delegation, Discernment, Diligence"
    return render_packet(records, dimension_order=order, facts_label="recovery_day_v1").text


@pytest.mark.parametrize("quote", [False, True], ids=["plain", "quote"])
def test_recovery_day_packet_is_byte_identical_to_its_golden(quote):
    name = "recovery_day_packet_quote.md" if quote else "recovery_day_packet.md"
    assert render(quote) == (FIXTURES / name).read_text()
