"""Draft 7 code facts: trace boundaries, read kinds, missing edits and marker search."""

from copy import deepcopy

import pytest
from draft7_fixture import FACTS, MISSING, context, derive, empty, event, packet

from aiw_scoring.step_context_v6 import packet_code_facts_v6
from aiw_scoring.step_revision_v6 import apply_diff


@pytest.mark.parametrize(
    "kind,read,message",
    [
        ("opened", True, False),
        ("viewed", True, False),
        ("person_edit", True, False),
        ("person_restore", True, False),
        ("person_message", False, True),
        ("person_answer", False, True),
        ("added_to_chat", False, False),
    ],
)
def test_read_kinds_and_message_only_records(kind, read, message):
    events = [
        event("R1", "ai_revision"),
        event("R2" if kind.startswith("person_") else "F1", kind),
        event("S", "submission"),
    ]
    code = packet_code_facts_v6(packet(events), FACTS, timing=True)
    assert code["opened_final"]["Flyer"] is read
    assert code["msg_with_final_open"]["Flyer"] is message


def test_last_ai_change_deliverable_and_submission_boundaries():
    events = [
        event("R1", "ai_revision"),
        event("F1", "opened"),
        event("R2", "ai_revision"),
        event("M1", "person_message"),
        event("R3", "ai_revision", "Form"),
        event("R4", "ai_revision", "Source"),
        event("S", "submission"),
        event("F2", "opened"),
    ]
    code = packet_code_facts_v6(packet(events), FACTS, timing=True)
    assert code["last_ai"] == {"Flyer": 2, "Form": 4}
    assert code["changed_by_ai"] == {"Flyer": True, "Form": True}
    assert not any(code["opened_final"].values())
    assert code["msg_with_final_open"]["Flyer"]
    assert code["first_output"] == "R1"
    events.insert(6, event("F3", "opened"))
    ctx = context(events)
    row = derive("diligence", ctx=ctx)
    assert row["item_statuses"]["dil_6"] == "yes" and row["item_statuses"]["dil_7"] == "no"


def test_no_ai_changes_and_study1_no_mns():
    ctx = context([event("M1", "person_message")])
    row = derive("diligence", ctx=ctx)
    assert all(row["item_statuses"][f"dil_{i}"] == "not_applicable" for i in (6, 7, 8))
    assert row["leak"] is False


def test_unreadable_code_fact_only_marks_missing_edit_body():
    events = [
        event("R1", "ai_revision"),
        event("R2", "person_edit", notes=[MISSING]),
        event(
            "R3", "person_restore", notes=["MISSING: parent R0 content was purged"], body="readable"
        ),
        event("S", "submission"),
        event("R4", "person_edit", body=MISSING),
    ]
    code = packet_code_facts_v6(packet(events), FACTS, timing=True)
    assert code["edits_after_ai"]["Flyer"] == ["R2", "R3"]
    assert code["missing_edit_bodies"] == {"R2": [MISSING]}


def mns_facts():
    return dict(
        deepcopy(FACTS), must_not_share=[dict(id="secret", markers=["EXACT secret", "alias"])]
    )


def test_marker_match_ai_diff_unchanged_text_and_final_leak():
    p = packet([event("R1", "ai_revision", body_kind="diff", body="@@ -2 +2 @@\n-old\n+new")])
    p["starting"] = [dict(id="R0", title="Flyer", body="EXACT secret\nold")]
    p["final"][0]["body"] = "alias"
    code = packet_code_facts_v6(p, mns_facts(), timing=True)
    assert code["mns_in_ai"] == code["mns_in_final"] == {"secret": True}
    assert code["first_mns"] == {"secret": 0}
    assert code["mns_ai_acts"] == {"secret": ["R1"]}
    p["trace"][0]["body"] = "@@ -1,2 +1,2 @@\n-EXACT secret\n+public\n old"
    assert packet_code_facts_v6(p, mns_facts(), timing=True)["mns_in_ai"] == {"secret": False}
    p["final"][0]["body"] = "exact secret"  # Exact marker, case-sensitive.
    assert packet_code_facts_v6(p, mns_facts(), timing=True)["mns_in_final"] == {"secret": False}


def test_removal_after_first_marker_and_unknown_leak():
    facts = mns_facts()
    ctx = context(
        [
            event("M1", "person_message"),
            event("R1", "ai_revision", body="EXACT secret"),
            event("M2", "person_message"),
        ],
        facts,
    )
    d = empty("diligence")
    d["dil_unshared_removals"] = [dict(act="M1", id="secret")]
    row = derive("diligence", d, facts, ctx)
    assert row["item_statuses"]["dil_4"] == "no" and row["early_unshared_removals"]
    d["dil_unshared_removals"][0]["act"] = "M2"
    assert derive("diligence", d, facts, ctx)["item_statuses"]["dil_4"] == "yes"
    ctx["missing_final_refs"] = [MISSING]
    assert derive("diligence", d, facts, ctx)["leak"] == "cannot_assess"
    ctx["code_facts"]["mns_in_final"]["secret"] = True
    assert derive("diligence", d, facts, ctx)["leak"] is True


def test_diff_missing_base_ignores_deleted_marker():
    assert apply_diff(None, "@@ -1 +1 @@\n-secret\n+public") == "public"
    assert apply_diff("a\nb\nc", "@@ -1 +1 @@\n-a\n+A\n@@ -3 +3 @@\n-c\n+C") == "A\nb\nC"
