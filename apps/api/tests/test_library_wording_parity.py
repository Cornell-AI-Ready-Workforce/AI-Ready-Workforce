"""The package library copies the API feedback wording without importing the API."""

from aiw_scoring.cards_b_data import PRAISE_PAIRS
from aiw_scoring.library import load_entries, load_snapshot
from app.services.steps_af_phrases import AF_PHRASES, NESTED_IN


def test_library_feedback_wording_matches_live_api_tables():
    entries = {**load_entries(), **load_entries(snapshot=load_snapshot("s3"))}
    assert {key: e["phrase"] for key, e in entries.items() if e["phrase"] is not None} == AF_PHRASES
    assert {key: e["nested_in"] for key, e in entries.items() if e["nested_in"] is not None} == NESTED_IN
    assert PRAISE_PAIRS == NESTED_IN
