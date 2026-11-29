"""Candidate-safe quote admission for feedback copy."""

import pytest

from app.services.candidate_feedback_safety import quote_is_admissible


@pytest.mark.parametrize("quote,admissible", [
    ("confidential", True), ("confidence", True), ("hidden fees", True),
    ("a_b.txt", True), ("a_​b", True), ("a@example.test", False),
    ("https://example.test", False),
])
def test_quote_admissibility_matches_fixed_text(quote, admissible):
    assert quote_is_admissible(quote) is admissible


@pytest.mark.parametrize("quote", [
    "hidden", "planted", "seeded", "answer key", "ground_truths", "rubrics",
    "internal_diagnostics", "reviewer-only", "instructor-keys",
])
def test_live_feedback_quotes_allow_instrument_words(quote):
    assert quote_is_admissible(quote) is True
