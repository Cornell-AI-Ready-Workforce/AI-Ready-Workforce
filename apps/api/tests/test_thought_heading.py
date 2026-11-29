"""Thought-heading rules with synthetic summary parts."""

import pytest

from app.services.candidate_workspace_turn.thought_heading import latest_heading


def part(heading: str) -> str:
    return f"**{heading}**\n\nThese notes cover the next step.\n\n"


@pytest.mark.parametrize("raw,clean", [
    ("My Thought Process on Labeling the Falcon Enclosures", "Labeling the Falcon Enclosures"),
    ("Planning a Winter Bird Count: A Thought Process", "Planning a Winter Bird Count"),
    ("My Thought Process Regarding the Lamp and Lantern Inventory", "Lamp and Lantern Inventory"),
    ("My Thought Process for the Repair Workshop Schedule", "Repair Workshop Schedule"),
    ("My Thought Process in Summarizing the Tram Routes", "Summarizing the Tram Routes"),
    ("My Thought Process: Mapping the Walking Routes", "Mapping the Walking Routes"),
    ("My Thoughts on the Repair Workshop Schedule", "Repair Workshop Schedule"),
    ("Repair Workshop Schedule - My Thought Process", "Repair Workshop Schedule"),
    ("Riverside Park Cleanup: My Thought Process", "Riverside Park Cleanup"),
    ("Sorting the Field Notes", "Sorting the Field Notes"),
])
def test_headings_are_cleaned_with_model_casing(raw, clean):
    assert latest_heading(part(raw)) == clean


@pytest.mark.parametrize("raw", [
    "My Thought Process for Responding to the Request",
    "My Thought Process",
    "My Thought Process Summary",
    "My Thought Process in Responding to Your Request",
])
def test_meta_heading_is_unusable(raw):
    assert latest_heading(part(raw)) is None


def test_sub_heading_is_skipped():
    text = part("Measuring Garden Beds") + "**Garden Checklist:**\n\n1. Count the benches.\n\n"
    assert latest_heading(text) == "Measuring Garden Beds"


def test_latest_usable_heading_wins():
    text = part("Counting Harbor Boats") + part("Listing Harbor Repairs")
    assert latest_heading(text) == "Listing Harbor Repairs"
    assert latest_heading(text + part("My Thought Process for Responding to the Request")) == "Listing Harbor Repairs"


def test_unclosed_bold_is_not_a_heading():
    assert latest_heading("**Listing Harbor Repairs") is None
    assert latest_heading(part("Counting Harbor Boats") + "**Listing Harbor\n\n") == "Counting Harbor Boats"


def test_heading_line_must_be_complete():
    assert latest_heading("**Listing Harbor Repairs**") is None
    assert latest_heading("**Listing Harbor Repairs**\n") == "Listing Harbor Repairs"


def test_inline_bold_is_not_a_heading():
    assert latest_heading("**Note** the tide turns at 09:20.\n\n") is None
    assert latest_heading("**Route Review** and **Map Review**\n\n") is None
    assert latest_heading("I keep the **River Crossing Map** separate.\n\n") is None


def test_heading_must_start_a_summary_part():
    assert latest_heading("I checked the plan.\n**Listing Harbor Repairs**\n\n") is None


@pytest.mark.parametrize("heading,usable", [
    ("Map", False),
    ("Route Review", True),
    (" ".join(["Word"] * 12), True),
    (" ".join(["Word"] * 13), False),
    ("Reconciling " + "x" * 160, False),
])
def test_heading_length_bounds(heading, usable):
    assert latest_heading(part(heading)) == (heading if usable else None)
