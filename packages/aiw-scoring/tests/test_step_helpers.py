"""Direct checks of step helpers whose tests in the private research repository needed
lab code (L525 move).

Synthetic act ids and answers only.
"""

import json

import pytest

from aiw_scoring.errors import RescoreError
from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_derive import derive
from aiw_scoring.step_issues_v6 import correct_issues
from aiw_scoring.step_join_v6 import apply_chains, closed_items, latest_checks
from aiw_scoring.step_scorer_log import call_rows, repair_tail, run_lock
from aiw_scoring.step_scorer_start import StartRefusal
from aiw_scoring.step_scorer_validation import validate_content
from aiw_scoring.tier_levels import tiers_from_shares


@pytest.mark.parametrize("call,version", [
    # Each entry point refuses an unsupported version before reading its arguments.
    (lambda v: derive("delegation", {}, {}, 2, v), 5),
    (lambda v: validate_content("{}", "delegation", {}, {}, {}, v), 4),
    (lambda v: scoring_context("", {}, v), 4),
])
def test_deleted_steps_versions_are_refused(call, version):
    with pytest.raises(ValueError, match="^unsupported steps version$"):
        call(version)


def test_chain_rules_keep_the_latest_raise_in_trace_order():
    later = dict(item="a", raised_by="M2", closed_by="open")
    earlier = dict(item="a", raised_by="M1", closed_by="R3")
    positions = dict(M1=1, M2=2, R3=3)
    assert latest_checks([later, earlier], positions) == [later]
    assert closed_items([later, earlier], positions) == set()
    assert closed_items([earlier], positions) == {"a"}
    with pytest.raises(ValueError, match="^missing_act_positions$"):
        latest_checks([later, earlier], {})


def test_named_check_chains_reopen_items_without_an_ai_report():
    entries = [
        dict(
            act="M0",
            items=[
                dict(item="x", reported_by="M1", closed_by="R2"),
                dict(item="y", reported_by=None, closed_by="R2"),
                dict(item="z", reported_by="A1", closed_by="open"),
            ],
        )
    ]
    kinds = dict(M0="person_message", A1="ai_message", M1="person_message", R2="person_edit")
    rejected, failures = apply_chains(entries, dict(M0=0, A1=1, M1=2, R2=3), kinds)
    assert rejected == []
    assert failures == [
        dict(act="M0", item="x", reason="report_not_ai"),
        dict(act="M0", item="y", reason="report_missing"),
    ]
    assert [item["closed_by"] for item in entries[0]["items"]] == ["open", "open", "open"]


def test_discernment_issue_closers_follow_kind_and_order():
    entries = [
        dict(raised_by="M0", closed_by="R1"),
        dict(raised_by="M0", closed_by="A1"),
        dict(raised_by="M1", closed_by="M0"),
    ]
    context = dict(
        act_positions=dict(M0=0, A1=1, R1=2, M1=3),
        act_kinds=dict(M0="person_message", A1="ai_message", R1="ai_revision", M1="person_message"),
    )
    rejected, ai_messages = correct_issues(entries, context)
    assert rejected == [dict(field="dis_issues", index=2, act="M0", kind="person_message")]
    assert ai_messages == [dict(field="dis_issues", index=1, act="A1", kind="ai_message")]
    assert entries[2]["closed_by"] == "open"


def test_call_journal_lock_tail_repair_and_row_collapse(tmp_path, capsys):
    with run_lock(tmp_path / "out"):
        with pytest.raises(StartRefusal, match="^run directory in use$"):
            with run_lock(tmp_path / "out"):
                pass
    journal = tmp_path / "calls.jsonl"
    journal.write_bytes(b'{"nonce": "n1", "result": "completed"}\n{"nonce": "n1"')
    repair_tail(journal)
    assert journal.read_bytes() == b'{"nonce": "n1", "result": "completed"}\n'
    journal.write_bytes(journal.read_bytes() + b'{"nonce": "n1", "result": "accepted"}')
    repair_tail(journal)
    assert capsys.readouterr().out.splitlines() == [
        "dropped_incomplete_call_lines=1",
        "dropped_incomplete_call_lines=0",
    ]
    rows = call_rows(journal.read_bytes() + json.dumps(dict(result="x")).encode())
    assert rows == [dict(nonce="n1", result="accepted"), dict(result="x")]


def test_tier_tables_refuse_unknown_items_with_a_rescore_error():
    with pytest.raises(RescoreError, match="^tier_levels_unknown_item: synthetic_item$"):
        tiers_from_shares({"synthetic_item": 0.5}, starting_tiers={})
