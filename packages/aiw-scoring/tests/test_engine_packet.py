"""Engine packet renderer against the legacy snapshot path, on synthetic rows only."""

import hashlib
import json
import zipfile
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from aiw_scoring import packets
from aiw_scoring.archive import Snapshot, packet_inputs_from_snapshot, records_from_snapshot
from aiw_scoring.engine_packet import SessionRecords, Task1Context, render_packet

START = datetime(2026, 10, 27, tzinfo=UTC)
A1, A2, B1 = (str(UUID(int=n)) for n in (1, 2, 3))
PEOPLE = {A1: ("person-a", 1), A2: ("person-a", 2), B1: ("person-b", 1)}
ORDER, LABEL = "Description, Delegation, Discernment, Diligence", "v1 (27 Oct 2026)"
REPORT = "check the venue capacity against the headcount before you send the final budget table"
CHAT = "split the costs per person and show the cheapest option first in the table"
SEED = "Plan the synthetic offsite for twelve people and send a budget."
DECK = '<section data-slide="1"><h1>Venues</h1><p>{}</p></section>'
SERVED = {"cards": [{"text": REPORT, "quote": CHAT}], "top_tip": {"text": "Keep going."}}


def event(sid, at, kind, actor="system", **payload):
    occurred = (START + timedelta(seconds=at)).isoformat()
    return dict(
        session_id=sid,
        stream_position=at,
        event_type=kind,
        occurred_at=occurred,
        actor=actor,
        payload=payload,
    )


def doc(*texts):
    kinds = [("heading", {"level": 1}), ("list_item", {"list_type": "ordered"})]
    kinds += [("list_item", {"list_type": "ordered"}), ("paragraph", None)]
    return {
        "blocks": [
            {"block_type": kind, "text": text, "attributes": attributes}
            for (kind, attributes), text in zip(kinds, texts, strict=False)
        ]
    }


def tables(sid, body, seed=SEED):
    def revision(rid, artifact, reason, content, parent=None, number=1, at=0, metadata=None):
        created = (START + timedelta(seconds=at)).isoformat()
        return dict(
            session_id=sid,
            revision_id=rid,
            artifact_id=artifact,
            creation_reason=reason,
            content=content,
            parent_revision_id=parent,
            revision_number=number,
            created_at=created,
            metadata=metadata or {},
        )

    def message(mid, role, text, **metadata):
        return dict(session_id=sid, message_id=mid, role=role, body=text, metadata=metadata)

    question = {"options": [{"id": "o1", "label": "Hall", "description": "Seats 40"}]}
    brief = {
        "title": "Synthetic offsite",
        "objective": "Plan the offsite.",
        "primary_source": {"label": "request.md"},
        "deliverables": [{"key": "plan", "label": "Plan"}],
    }
    return dict(
        sessions=[{"id": sid, "policy": {"cowork_brief": brief}}],
        events=[
            event(sid, 0, "session_started"),
            event(sid, 1, "workspace_message_appended", message_id="p1"),
            event(sid, 2, "workspace_message_appended", message_id="m1"),
            event(
                sid, 3, "assistant_turn_started", assistant_turn_id="t1", request_message_id="m1"
            ),
            event(sid, 4, "assistant_turn_failed", assistant_turn_id="t1"),
            event(
                sid, 5, "assistant_turn_started", assistant_turn_id="t2", request_message_id="m1"
            ),
            event(sid, 6, "workspace_message_appended", message_id="q1"),
            event(sid, 7, "workspace_message_appended", message_id="m2"),
            event(
                sid, 8, "assistant_changeset_prepared", assistant_turn_id="t2", changeset_id="c1"
            ),
            event(
                sid,
                9,
                "changeset_applied",
                changeset_id="c1",
                status="applied",
                revisions=[{"revision_id": "r2", "artifact_id": "plan"}],
            ),
            event(sid, 10, "workspace_message_appended", message_id="a1"),
            event(sid, 11, "assistant_turn_completed", assistant_turn_id="t2"),
            event(
                sid,
                12,
                "workspace_artifact_opened",
                "candidate",
                trigger="candidate",
                title="plan.md",
                artifact_id="plan",
                revision_id="r2",
            ),
            event(sid, 13, "workspace_artifact_viewed", artifact_id="src", view_mode="preview"),
            event(sid, 14, "artifact_revision_saved", "candidate", revision_id="r3"),
            event(
                sid,
                15,
                "workspace_deliverable_selection_changed",
                "candidate",
                deliverable_key="plan",
                artifact_id="plan",
                artifact_revision_id="r3",
            ),
            event(
                sid,
                600,
                "session_submitted",
                "candidate",
                source="candidate_submit",
                workspace_deliverables=[
                    {"deliverable_key": "plan", "artifact_id": "plan", "revision_id": "r3"}
                ],
            ),
        ],
        workspace_messages=[
            message("p1", "candidate", "Start the plan.", interaction_type="starting_suggestion"),
            message("m1", "candidate", body, open_artifact_path="plan.md"),
            message("q1", "assistant", "Which venue?", question=question),
            message(
                "m2",
                "candidate",
                "The hall.",
                interaction_type="question_answer",
                question_message_id="q1",
                selected_option_id="o1",
            ),
            message("a1", "assistant", "I added the venues."),
        ],
        artifacts=[
            dict(session_id=sid, artifact_id="src", title="sources/request.md", status="source"),
            dict(session_id=sid, artifact_id="plan", title="plan.md", status="draft"),
        ],
        artifact_revisions=[
            revision("r0", "src", "system_seed", seed),
            revision("r1", "plan", "import", doc("Plan", "Venue", "Budget")),
            revision("r2", "plan", "ai_edit", doc("Plan", "Hall", "Budget", "Note"), "r1", 2, 9),
            revision("r3", "plan", "user_edit", doc("Plan", "Hall", "Cost"), "r2", 3, 14),
        ],
        changesets=[dict(session_id=sid, changeset_id="c1", note="Added the venues.")],
        workspace_context_items=[],
    )


def bodies():
    return {
        A1: tables(A1, "Draft the plan for the offsite."),
        A2: tables(A2, f"Please {REPORT} and also {CHAT} now."),
        B1: tables(B1, "Draft a plan.", seed=f"{SEED} Always {REPORT}."),
    }


def write_snapshot(root, sessions, *, scores=None):
    names = ("participants", "sessions", "events", "workspace_messages", "artifacts")
    raw = {
        name: [] for name in (*names, "artifact_revisions", "changesets", "workspace_context_items")
    }
    for sid, rows in sessions.items():
        person, task = PEOPLE[sid]
        raw["participants"].append(
            dict(session_id=sid, is_preview=False, attempt_group_id=person, attempt_index=task)
        )
        for name, values in rows.items():
            raw[name].extend(reversed(values) if name == "events" else values)
    derived = {
        "scores": [dict(session_id=A1, session_record=SERVED)] if scores is None else scores,
        "feedback_chat_messages": [
            dict(session_id=A1, role="assistant", text=CHAT),
            dict(session_id=A1, role="candidate", text=REPORT),
        ],
    }
    root.mkdir(parents=True, exist_ok=True)
    digests = {}
    for kind, records in (("raw", raw), ("derived", derived)):
        members = {
            f"records/{name}.jsonl": "\n".join(json.dumps(row) for row in rows).encode()
            for name, rows in records.items()
        }
        files = {name: {"sha256": sha(body)} for name, body in members.items()}
        manifest = dict(export_kind=kind, run_id="synthetic-run", files=files)
        with zipfile.ZipFile(root / f"{kind}.zip", "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            for name, body in members.items():
                archive.writestr(name, body)
        digests[f"{kind}.zip"] = sha((root / f"{kind}.zip").read_bytes())
    (root / "sha256.json").write_text(json.dumps({"sha256": digests}))
    return root


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def legacy(root, sid, cohort):
    """The study1_rescore_build path: bulk traces, bulk blocklists, legacy render."""
    snapshot = Snapshot(root)
    task1_of = {s: A1 for s in cohort if s == A2}
    traces = packets.load_traces(snapshot, set(cohort) | set(task1_of.values()))
    blocked = packets.feedback_blocklists(snapshot, task1_of, traces).get(sid)
    task = PEOPLE[sid][1]
    return packets.render_packet(traces[sid], sid, task, ORDER, LABEL, blocked)[0]


def records(sid, rows):
    person, task = PEOPLE[sid]
    shuffled = {**rows, "events": list(reversed(rows["events"]))}
    return SessionRecords(session_id=sid, task=task, person_key=person, **shuffled)


def engine(sid, rows, **kwargs):
    packet = render_packet(records(sid, rows), dimension_order=ORDER, facts_label=LABEL, **kwargs)
    return packet.text


def sections(text):
    return {part.split("\n", 1)[0]: part for part in text.split("\n## ")[1:]}


@pytest.mark.parametrize(
    "heading,marker",
    [
        ("Brief", "### Request email: sources/request.md"),
        ("Starting deliverables", "**R1** · plan.md · starting template · `r1`"),
        ("Trace", "AI did not reply to M1 (turn failed after 1 s; a later AI turn completed)"),
        ("Final deliverables", "### Plan: plan.md, final revision R3 `r3`"),
    ],
)
def test_each_section_equals_legacy(tmp_path, heading, marker):
    rows = bodies()
    root = write_snapshot(tmp_path / "snap", rows)
    expected, actual = legacy(root, A1, [A1]), engine(A1, rows[A1])
    assert marker in sections(expected)[heading]
    assert sections(actual)[heading] == sections(expected)[heading]
    assert actual == expected
    loaded = records_from_snapshot(root, A1)
    assert render_packet(loaded, dimension_order=ORDER, facts_label=LABEL).text == expected


def test_stats_equal_legacy_and_give_the_index_columns(tmp_path):
    rows = bodies()
    root = write_snapshot(tmp_path / "snap", rows)
    traces = packets.load_traces(Snapshot(root), [A1])
    text, expected = packets.render_packet(traces[A1], A1, 1, ORDER, LABEL, None)
    packet = render_packet(records(A1, rows[A1]), dimension_order=ORDER, facts_label=LABEL)
    assert packet == (text, expected) and packet.stats.session_class == "recovered"
    assert packet.index_fields() == dict(
        word_count=expected.words,
        ai_turns=2,
        dead_turns=1,
        recovered_turns=1,
        ai_output=False,
        ai_failure=False,
        session_class="recovered",
    )
    rows[A1]["events"][5:] = rows[A1]["events"][-1:]
    failed = render_packet(records(A1, rows[A1]), dimension_order=ORDER, facts_label=LABEL)
    assert failed.stats.session_class in ("no_output", "output_then_failure")
    assert failed.index_fields()["ai_failure"] is True


def test_message_entries_equal_legacy(tmp_path):
    rows = bodies()
    expected = legacy(write_snapshot(tmp_path / "snap", rows), A1, [A1])

    def entries(text):
        return [c for c in sections(text)["Trace"].split("\n\n**")[1:] if c[0] in "MPA"]

    assert entries(engine(A1, rows[A1])) == entries(expected)
    joined = "\n".join(entries(expected))
    for text in (
        "Platform prompt sent with one tap",
        "Person message (open document: plan.md)",
        "AI question",
        "Person answer to A1, picked option: Hall",
        "AI change to plan.md",
        "- Option: Hall: Seats 40",
    ):
        assert text in joined


def test_purged_content_equals_legacy(tmp_path):
    rows = bodies()
    rows[A1]["artifact_revisions"][2]["content"] = None
    expected = legacy(write_snapshot(tmp_path / "snap", rows), A1, [A1])
    assert "MISSING: revision r2 content was purged" in expected
    assert "MISSING: parent r2 content; diff from empty" in expected
    assert engine(A1, rows[A1]) == expected


def test_deck_html_v1_equals_legacy(tmp_path):
    rows = bodies()
    deck = {"content_mode": "deck_html_v1"}
    rows[A1]["artifacts"].append(
        dict(session_id=A1, artifact_id="deck", title="deck.html", status="draft")
    )
    for rid, parent, text in (("d1", None, "Hall"), ("d2", "d1", "Park")):
        revision = deepcopy(rows[A1]["artifact_revisions"][1])
        revision.update(revision_id=rid, artifact_id="deck", parent_revision_id=parent)
        revision.update(content=DECK.format(text), metadata=deck, created_at=START.isoformat())
        revision["creation_reason"] = "import" if parent is None else "user_edit"
        rows[A1]["artifact_revisions"].append(revision)
    rows[A1]["events"].insert(-1, event(A1, 16, "artifact_revision_saved", revision_id="d2"))
    expected = legacy(write_snapshot(tmp_path / "snap", rows), A1, [A1])
    assert "## Slide 1\n### Venues\nHall" in expected
    assert " ## Slide 1\n@@ -2,2 +2,2 @@\n ### Venues\n-Hall\n+Park" in expected
    assert engine(A1, rows[A1]) == expected


def test_unmapped_last_step_raises_like_legacy(tmp_path):
    rows = bodies()
    rows[A1]["events"][-1:-1] = [
        event(A1, 20, "assistant_turn_started", assistant_turn_id="t3"),
        event(A1, 21, "assistant_workspace_tool_requested", assistant_turn_id="t3", tool_name="x"),
    ]
    root = write_snapshot(tmp_path / "snap", rows)
    with pytest.raises(ValueError, match="unmapped assistant last step"):
        legacy(root, A1, [A1])
    with pytest.raises(ValueError, match="unmapped assistant last step"):
        engine(A1, rows[A1])


@pytest.mark.parametrize("cohort,marks", [((A1, A2), 2), ((A1, A2, B1), 1)])
def test_task2_mask_equals_legacy_with_cohort_seeds(tmp_path, cohort, marks):
    rows = bodies()
    root = write_snapshot(tmp_path / "snap", rows)
    expected = legacy(root, A2, cohort)
    assert expected.count(packets.FEEDBACK_MARK) == marks
    assert (REPORT in expected) == (marks == 1)
    first, context = packet_inputs_from_snapshot(root, [A2], cohort)[A2]
    assert context.trace.session_id == A1 and context.session_record["top_tip"]
    actual = render_packet(first, dimension_order=ORDER, facts_label=LABEL, task1=context)
    assert actual.text == expected
    rebuilt = Task1Context(
        context.session_record,
        context.feedback_chat_messages,
        records(A1, rows[A1]),
        [row for sid in cohort for row in rows[sid]["artifact_revisions"]],
    )
    assert engine(A2, rows[A2], task1=rebuilt) == expected


def test_task2_context_rules(tmp_path):
    rows = bodies()
    root = write_snapshot(tmp_path / "snap", rows)
    _, context = packet_inputs_from_snapshot(root, [A2], [A1, A2])[A2]
    with pytest.raises(ValueError, match="task2_requires_task1_context"):
        engine(A2, rows[A2])
    with pytest.raises(ValueError, match="task1_context_requires_task2"):
        engine(A1, rows[A1], task1=context)
    stranger = Task1Context(None, [], records(B1, rows[B1]), [])
    with pytest.raises(ValueError, match="task1_context_mismatch"):
        engine(A2, rows[A2], task1=stranger)
    rows[A1]["events"][0]["session_id"] = B1
    with pytest.raises(ValueError, match="record_session_mismatch"):
        engine(A1, rows[A1])
    assert packet_inputs_from_snapshot(root, [A1], [A1])[A1][1] is None
