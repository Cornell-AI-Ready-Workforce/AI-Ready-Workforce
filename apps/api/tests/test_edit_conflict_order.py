"""A later manual save must survive a worker or database clock difference."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.services.candidate_workspace_turn import edit_conflict as check


def proposal(monkeypatch, before, saved, proposed, *, seconds=1, order=3):
    now = datetime.now(timezone.utc)
    request = dict(session_id=str(uuid4()), message_id="request", created_at=now)
    revisions = [
        dict(revision_id="original", created_at=now, created_by_actor="system", content=before),
        dict(revision_id="save", created_at=now + timedelta(seconds=seconds),
             created_by_actor="candidate", client_save_id="client", content=saved),
    ]
    events = [
        dict(event_type="workspace_message_appended", payload=dict(message_id="request"), stream_position=2),
        dict(event_type="artifact_revision_saved", payload=dict(revision_id="save"), stream_position=order),
    ]
    if order is None:
        events.pop()
    monkeypatch.setattr(check.workspace_service, "list_revisions", lambda *a, **k: revisions)
    operation = dict(operation_type="update_artifact", target_artifact_id="draft", base_revision_id="save",
                     operation_payload=dict(content=proposed, metadata=dict(path="draft.md")))
    check.check_participant_edits(request, (operation,), check.event_positions(events))


@pytest.mark.parametrize("order", [3, None])
def test_earlier_clock_cannot_hide_later_event(monkeypatch, order):
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, "20", "16", "12", seconds=-5, order=order)


def test_later_clock_cannot_turn_an_earlier_event_into_a_conflict(monkeypatch):
    proposal(monkeypatch, "20", "16", "12", seconds=5, order=1)


@pytest.mark.parametrize("before,saved,extra", [
    ("Plan\n\n| Name | RSVP |\n|---|---|\n| Kim | Yes |\n\nNotes", "Plan\n\nNotes",
     "\n\n| Item | Cost |\n|---|---|\n| Room | 200 |"),
    ("Intro\n---\nOld section\nEnd", "Intro\nEnd", "\n---\nNew section"),
])
def test_new_section_can_use_the_same_separator_elsewhere(monkeypatch, before, saved, extra):
    proposal(monkeypatch, before, saved, saved + extra)


@pytest.mark.parametrize("heading", ["", "Agenda\n"])
def test_new_task_can_reuse_a_placeholder_after_two_corrections(monkeypatch, heading):
    before = "Title\nDate: March 2\nOwner: TBD\nEnd"
    saved = "Title\nDate: March 3\nOwner: Kim\nEnd"
    proposal(monkeypatch, before, saved, heading + saved + "\nTask 2\nOwner: TBD")


@pytest.mark.parametrize("new", ["X", "Removed"])
def test_any_insert_at_the_deletion_point_conflicts(monkeypatch, new):
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, "A\nRemoved\nB", "A\nB", f"A\n{new}\nB")


@pytest.mark.parametrize("after", ["X\nRemoved\nY", "X\nY", "Joined"])
def test_rewrite_across_a_deletion_point_conflicts(monkeypatch, after):
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, "A\nRemoved\nB", "A\nB", after)


@pytest.mark.parametrize("after", ["A\nX", "X\nB", "A\nRemoved", "Removed\nB"])
def test_adjacent_revisions_still_allowed(monkeypatch, after):
    proposal(monkeypatch, "A\nRemoved\nB", "A\nB", after)


def test_inserted_paragraph_diff_only_adds_the_paragraph_and_separator(monkeypatch):
    with pytest.raises(check.ParticipantEditConflict) as conflict:
        proposal(monkeypatch, "A\n\nB", "A\n\nP\n\nB", "A\n\nQ\n\nB")
    assert conflict.value.result["saved_text"] == "P"
    assert conflict.value.result["user_diff"].splitlines()[3:] == ["+P", "+"]


def test_new_paragraph_at_a_deleted_paragraph_boundary(monkeypatch):
    with pytest.raises(check.ParticipantEditConflict) as conflict:
        proposal(monkeypatch, "A\n\nP\n\nB", "A\n\nB", "A\n\nQ\n\nB")
    assert conflict.value.result["user_diff"].splitlines()[3:] == ["-P", "-"]


def test_restored_table_row_with_a_changed_owner_above(monkeypatch):
    saved = "| Task | Owner |\n|---|---|\n| Draft | Ana |\n| Send | Cam |"
    before = saved.replace("| Send", "| Review | Bo |\n| Send")
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, before.replace("Ana", "Ana L."))


@pytest.mark.parametrize(("before", "saved", "proposed"), [
    ("A\nB\nB", "A\nA\nB", "A\nC\nB"),
    ("A\nB\nA", "A\nA", "A\nB\nA"),
    ("A\nA\nB", "A\nB", "A\nA\nB"),
    ("A\nA\nB", "A\nB\nA", "A\nC\nA"),
])
def test_repeated_lines_cannot_hide_overwrites(monkeypatch, before, saved, proposed):
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, proposed)


@pytest.mark.parametrize("proposed", ["C\nA\nB", "A\nA\nC", "A\nA\nX\nB"])
def test_repeated_lines_allow_independent_changes(monkeypatch, proposed):
    proposal(monkeypatch, "A\nB\nB", "A\nA\nB", proposed)


def test_unrelated_removals_keep_separate_neighbors(monkeypatch):
    proposal(monkeypatch, "A\nX\nB\nC\nY\nD", "A\nB\nC\nD", "Y\nB\nC\nD")
    proposal(monkeypatch, "A\nB\nA", "A\nA", "B\nA")


def test_a_surviving_copy_allows_a_new_one_away_from_the_deletion(monkeypatch):
    before = "A\nTBD\nB\nTBD\nC"
    saved = "A\nB\nTBD\nC"
    proposal(monkeypatch, before, saved, saved + "\nD\nTBD")
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, before)


def test_a_placeholder_can_be_added_beside_a_correction_but_cannot_replace_it(monkeypatch):
    before = "A\nTBD\nB\nTBD\nC"
    saved = "A\nMarch 3\nB\nTBD\nC"
    proposal(monkeypatch, before, saved, "Plan\nA\nTBD\nD\nMarch 3\nB\nTBD\nC")
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, "A\nTBD\nB\nTBD\nC\nD\nMarch 3")


def test_moving_a_line_leaves_a_deletion_point_even_at_eof(monkeypatch):
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, "Food\nRoom\nDate\nAV", "AV\nFood\nRoom\nDate", "AV\nFood\nRoom\nDate\nHosts")


def test_only_the_overwritten_correction_is_in_conflict(monkeypatch):
    before = "A\nTBD\nB\nTBD\nC\nMonday"
    saved = "A\nMarch 3\nB\nTBD\nC\nTuesday"
    proposed = "Plan\nA\nMarch 3\nB\nTBD\nC\nMonday\nTuesday"
    proposal(monkeypatch, before, saved, proposed)
    with pytest.raises(check.ParticipantEditConflict) as conflict:
        proposal(monkeypatch, before, saved, proposed.removesuffix("\nTuesday"))
    assert conflict.value.result["saved_text"] == "Tuesday"


def test_moved_line_is_the_only_edit_in_conflict_context(monkeypatch):
    with pytest.raises(check.ParticipantEditConflict) as conflict:
        proposal(monkeypatch, "Food\nRoom\nDate\nAV", "AV\nFood\nRoom\nDate", "Music\nLunch\nRoom\nDate")
    assert conflict.value.result["saved_text"] == "AV"


@pytest.mark.parametrize("lines,ambiguous", [
    ("Subject: Kickoff\nHi team,\nTuesday\nBudget", False),
    ("Budget\nThanks\nHi team,\nTuesday", True),
    ("Budget\nThanks\nHi team,\nTuesday\nP.S.", True),
])
def test_a_shift_keeps_the_line_but_an_ambiguous_block_swap_covers_it(monkeypatch, lines, ambiguous):
    before = "Hi team,\nMonday\nBudget\nThanks"
    saved = before.replace("Monday", "Tuesday")
    if ambiguous:
        with pytest.raises(check.ParticipantEditConflict):
            proposal(monkeypatch, before, saved, lines)
    else:
        proposal(monkeypatch, before, saved, lines)
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, lines.replace("Tuesday", "Wednesday"))


def test_reverting_the_persons_reordering_is_a_conflict(monkeypatch):
    proposal_before = "First\nSecond\nLast"
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, proposal_before, "Second\nFirst\nLast", proposal_before)


@pytest.mark.parametrize("proposed", [
    "Hi team,\nMonday\nTuesday\nBudget",
    "Monday\nHi team,\nTuesday\nBudget",
    "Hi team,\nMonday\nTuesday\nBudget\nThanks",
])
def test_inserting_old_wording_outside_the_corrected_line_is_allowed(monkeypatch, proposed):
    proposal(monkeypatch, "Hi team,\nMonday\nBudget\nThanks", "Hi team,\nTuesday\nBudget\nThanks", proposed)


@pytest.mark.parametrize("added", ["", "Hi team,", "Budget", "Closing", "Thanks"])
def test_shift_keeps_an_inserted_line_between_the_same_neighbors(monkeypatch, added):
    before = "Hi team,\nBudget\nClosing\nThanks"
    saved = f"Hi team,\n{added}\nBudget\nClosing\nThanks"
    proposal(monkeypatch, before, saved, f"Subject\nHi team,\n{added}\nBudget\nClosing")
    with pytest.raises(check.ParticipantEditConflict):
        proposal(monkeypatch, before, saved, "Subject\nHi team,\nWednesday\nBudget\nClosing")
