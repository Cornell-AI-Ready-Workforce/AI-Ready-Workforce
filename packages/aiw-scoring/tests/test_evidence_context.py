"""Synthetic context primitives compare against the frozen legacy implementation."""

import json
from dataclasses import replace

import pytest

from aiw_scoring.evidence_context import build_code_facts
from aiw_scoring.evidence_revision import apply_diff, revision_texts
from aiw_scoring.evidence_timing import file_timing
from aiw_scoring.rubric import load_rubric
from aiw_scoring.step_context_v6 import packet_code_facts_v6
from aiw_scoring.step_revision_v6 import apply_diff as legacy_diff
from aiw_scoring.step_revision_v6 import revision_texts as legacy_revisions
from aiw_scoring.step_timing_v11 import file_timing as legacy_timing


def event(name, kind, **values):
    return dict(id=name, kind=kind, label=name, **values)


def packet():
    return dict(
        brief=dict(deliverables=["memo", "deck"]),
        starting=[dict(id="I1", title="Report", body="secret\nalpha")],
        trace=[
            event("A1", "ai_message", body="synthetic"),
            event("M1", "person_message", body="report", open_document="Report"),
            event(
                "R1",
                "ai_revision",
                title="Report",
                body="@@ -2 +2 @@\n-alpha\n+beta",
                body_kind="diff",
            ),
            event("M2", "person_message", body="continue", open_document="Report"),
            event("R2", "ai_revision", title="Slides", body="safe"),
            event("S1", "submission"),
            dict(id="D1", kind="opened", label="Person opened Slides"),
        ],
        final=[
            dict(deliverable="memo", title="Report", revision_id="R1", body="safe"),
            dict(deliverable="deck", title="Slides", revision_id="R2", body="safe"),
        ],
        header_notes=[],
    )


def policy_copy(spec):
    def thaw(value):
        if hasattr(value, "items"):
            return {key: thaw(child) for key, child in value.items()}
        if isinstance(value, tuple):
            return [thaw(child) for child in value]
        return value

    return replace(spec, policies=thaw(spec.policies))


@pytest.mark.parametrize("active", [False, True])
def test_context_matches_legacy_for_two_files_and_reconstructed_protected_text(active):
    parsed = packet()
    spec = load_rubric()
    facts = dict(must_not_share=[dict(id="secret", markers=["secret"])] if active else [])
    assert json.dumps(file_timing(spec, parsed)) == json.dumps(legacy_timing(parsed))
    result = build_code_facts(spec, parsed, facts)
    assert json.dumps(result) == json.dumps(packet_code_facts_v6(parsed, facts, timing=True))
    assert result["before_output_by_act"]["M2"]
    assert result["after_output_by_act"]["M2"]
    assert result["opened_final"] == {"memo": False, "deck": False}
    if active:
        assert result["mns_in_ai"] == {"secret": True}
        assert result["mns_in_final"] == {"secret": False}


@pytest.mark.parametrize(
    "base,delta",
    [
        (None, "@@ -1 +1 @@\n-old\n+visible"),
        ("first\nold\nlast", "@@ -2 +2 @@\n-old\n+new"),
        ("first\nold\nlast", "@@ -2 +2 @@\n-mismatch\n+visible"),
        ("first", "@@ -9 +1 @@\n-first\n+visible"),
        ("a\nb", "@@ -2 +2 @@\n-b\n+c\n@@ -1 +1 @@\n-a\n+d"),
        ("a", " slide heading\n@@ -1 +1 @@\n-a\n+b"),
        ("a", "@@ -0,0 +1 @@\n+new"),
        ("a\nb", "@@ -1,2 +1,2 @@\n a\n-b\n+c"),
    ],
)
def test_revision_diff_boundaries_match_legacy(base, delta):
    assert apply_diff(base, delta) == legacy_diff(base, delta)


@pytest.mark.parametrize("case", ["unchanged", "missing_body", "missing_parent", "restore"])
def test_revision_history_missing_and_unchanged_states_match_legacy(case):
    parsed = packet()
    entry = parsed["trace"][2]
    if case == "unchanged":
        entry.update(body=None, body_kind="full", notes=["No text change."])
    elif case == "missing_body":
        entry.update(body="MISSING: revision R1 content was purged", body_kind="full")
    elif case == "missing_parent":
        entry["notes"] = ["MISSING: parent R0"]
    else:
        entry["kind"] = "person_restore"
    assert json.dumps(revision_texts(parsed)) == json.dumps(legacy_revisions(parsed))


@pytest.mark.parametrize("case", ["messages", "event_kinds", "submission"])
def test_file_access_obeys_rubric_policies(case):
    spec = policy_copy(load_rubric())
    parsed = packet()
    facts = dict(must_not_share=[])
    ordinary = build_code_facts(spec, parsed, facts)
    if case == "messages":
        spec.policies["evidence"]["messages_count_as_open"] = True
        expected = {"memo": True, "deck": False}
    elif case == "event_kinds":
        spec.policies["evidence"]["file_events"].append("person_message")
        expected = {"memo": True, "deck": False}
    else:
        spec.policies["filters"]["final_read"]["before_submission"] = False
        expected = {"memo": False, "deck": True}
    changed = build_code_facts(spec, parsed, facts)
    assert changed["opened_final"] == expected
    assert changed["opened_final"] != ordinary["opened_final"]


@pytest.mark.parametrize("case", ["aggregation", "fallback", "submission"])
def test_file_timing_obeys_rubric_filters(case):
    spec = policy_copy(load_rubric())
    parsed = packet()
    parsed["trace"].append(event("M9", "person_message", body="continue"))
    ordinary = file_timing(spec, parsed)
    if case == "aggregation":
        spec.policies["filters"]["before_file"]["aggregation"] = "each_file"
        key, act = "before_output_by_act", "M2"
    elif case == "fallback":
        spec.policies["filters"]["after_file"]["fallback"] = "none"
        key, act = "after_output_by_act", "M2"
    else:
        spec.policies["filters"]["after_file"]["before_submission"] = True
        key, act = "after_output_by_act", "M9"
    assert ordinary[key][act] is True
    assert file_timing(spec, parsed)[key][act] is False
