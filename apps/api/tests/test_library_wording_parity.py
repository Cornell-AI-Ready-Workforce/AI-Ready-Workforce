"""The package library copies the API feedback wording without importing the API."""

from aiw_scoring.cards_b_select import PRAISE_PAIRS
from aiw_scoring.library import load_entries, load_snapshot
from app.services.steps_af_phrases import AF_PHRASES, NESTED_IN


def test_library_feedback_wording_matches_live_api_tables():
    entries = {**load_entries(), **load_entries(snapshot=load_snapshot("s3"))}
    assert {key: e["phrase"] for key, e in entries.items() if e["phrase"] is not None} == AF_PHRASES
    assert {key: e["nested_in"] for key, e in entries.items() if e["nested_in"] is not None} == NESTED_IN
    assert PRAISE_PAIRS == NESTED_IN


def test_approved_delegation_phrases_in_every_snapshot():
    for name in ("s1", "s2", "s3", "s4"):
        entries = load_entries(snapshot=load_snapshot(name))
        assert entries["del_10"]["phrase"] == "made a decision on something the AI found or wrote"
        assert entries["del_11"]["phrase"] == "told the AI to use its draft for the next piece of work"
