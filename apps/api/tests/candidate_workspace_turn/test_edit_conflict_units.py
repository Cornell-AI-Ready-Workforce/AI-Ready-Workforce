"""Conflicts in canonical output HTML and in blocks that contain removals."""

import pytest
from output_html_helpers import doc
from test_candidate_workspace_output_transactions import _artifact, save

from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.edit_conflict import check_participant_edits
from workspace_turn_helpers import _operation

from .test_participant_edit_conflict import MESSAGE, NOTE, OTHER, PATH, REMOVAL, call, response, turn as turn

OUTPUT = "outputs/file.html"
FIRST = '<p data-id="p1">First.</p>'
SECOND = '<p data-id="p2">Second.</p>'
THIRD = '<p data-id="p3">Third.</p>'


def manual_output(turn, body, *ops):
    artifact = _artifact(turn.session_id, doc("\n" + body + "\n"))
    turn.file = artifact["artifact_id"]
    turn.request()
    result = save(turn.client, turn.headers, artifact, list(ops))
    assert result.status_code == 201
    head = turn.head()
    assert head["format"] == "output_html_v1"
    return head


@pytest.mark.parametrize("target", ["sibling", "manual"])
@pytest.mark.parametrize("body,op,joined,unit", [
    pytest.param(
        f"  {FIRST}\n  {SECOND}\n  {THIRD}",
        {"kind": "insert_sibling", "after_id": "p1", "id": "pnew", "html": "New."},
        f'  <p data-id="pnew">New.</p>{SECOND}', '  <p data-id="pnew">New.</p>', id="paragraph",
    ),
    pytest.param(
        '<table><tbody>\n  <tr data-id="r1"><td data-id="c1">First.</td></tr>\n'
        '  <tr data-id="r2"><td data-id="c2">Second.</td></tr>\n</tbody></table>',
        {"kind": "insert_row", "after_id": "r1", "id": "rnew", "cells": [{"id": "cnew", "html": "New."}]},
        '</tr><tr data-id="r2">', '<td data-id="cnew">New.</td>', id="row",
    ),
    pytest.param(
        '<ul><li data-id="a">First.</li><li data-id="b">Second.</li></ul>',
        {"kind": "set_text", "id": "a", "expected_text": "First.", "html": "New."},
        'New.</li><li data-id="b">Second.', '<li data-id="a">New.</li>', id="list",
    ),
])
def test_neighboring_output_units(turn, body, op, joined, unit, target):
    head = manual_output(turn, body, op)
    assert joined in head["content"]
    proposed = head["content"].replace("Second." if target == "sibling" else "New.", "After.")
    result = turn.run(turn.write(proposed))
    if target == "sibling":
        assert result["kind"] == "change_set"
        assert turn.head()["content"] == proposed
    else:
        turn.unchanged(head["revision_id"])
        turn.conflict(unit, path=OUTPUT)


@pytest.mark.parametrize("side", ["before", "after", "in_place"])
def test_deleted_output_beside_blank(turn, side):
    head = manual_output(turn, f"{FIRST}\n{SECOND}\n{THIRD}", {"kind": "delete_element", "id": "p2"})
    assert f"{FIRST}\n\n{THIRD}" in head["content"]
    replacement = {
        "before": f"\n{SECOND}\n\n",
        "after": f"\n\n{SECOND}\n",
        "in_place": f"\n{SECOND}\n",
    }[side]
    turn.run(turn.write(head["content"].replace("\n\n", replacement, 1)))
    turn.unchanged(head["revision_id"])
    turn.conflict(FIRST + "\n\n" + THIRD, REMOVAL, OUTPUT)


def test_changed_indentation_is_still_an_edit(turn):
    turn.save(FIRST)
    turn.request()
    revision = turn.save("  " + FIRST)
    turn.run(turn.write(FIRST))
    turn.unchanged(revision)
    turn.conflict("  " + FIRST)


@pytest.mark.parametrize("side", ["before", "after"])
def test_insertions_at_the_edges_of_a_shorter_replacement_are_independent(turn, side):
    turn.save("H\nOrder 20 books.\nShip Friday.\nT")
    turn.request()
    turn.save("H\nOrder 16 books.\nT")
    middle = "Ship Friday.\nOrder 16 books." if side == "before" else "Order 16 books.\nShip Friday."
    proposed = f"H\n{middle}\nT"
    assert turn.run(turn.write(proposed))["changeset"]["status"] == "applied"
    assert turn.head()["content"] == proposed


def test_insertion_after_one_for_one_change(turn):
    turn.request()
    turn.save("16\nB")
    assert turn.run(turn.write("16\nA\nB"))["changeset"]["status"] == "applied"
    assert turn.head()["content"] == "16\nA\nB"


def test_emptied_file(turn):
    turn.request()
    revision = turn.save("")
    turn.run(turn.write("20\nB"), turn.write("12", call_id="retry"))
    turn.unchanged(revision)
    assert len(turn.results) == 2 and turn.results[0] == turn.results[1]
    turn.conflict("", REMOVAL)


@pytest.mark.parametrize("position", ["at_gap", "elsewhere", "new_heading"])
def test_only_an_overlapping_insert_blocks_the_whole_batch(turn, position):
    other = turn.create("Plan", OTHER)
    turn.save("Hi team,\nRoom: B2.\nAgenda: budget.\nThanks")
    turn.request()
    revision = turn.save("Hi team,\nAgenda: budget.\nThanks")
    saved = turn.head()["content"]
    proposed = {
        "at_gap": saved.replace("Agenda:", "Room: B2.\nAgenda:"),
        "elsewhere": "Room: B2.\n" + saved,
        "new_heading": "Subject: Kickoff\n" + saved,
    }[position]
    original = workspace_service.get_artifact(other)["latest_revision_id"]
    files = [
        {"path": OTHER, "base_revision_id": original, "content": "Revised plan"},
        {"path": PATH, "base_revision_id": revision, "content": proposed},
    ]
    result = turn.run(response(call("write", {**NOTE, "files": files})))
    if position == "at_gap":
        turn.unchanged(revision)
        turn.conflict("Hi team,\nAgenda: budget.", REMOVAL)
        assert workspace_service.get_artifact(other)["latest_revision_id"] == original
    else:
        assert result["changeset"]["status"] == "applied"
        assert turn.head()["content"] == proposed
        assert workspace_service.get_artifact(other)["latest_revision"]["content"] == "Revised plan"


@pytest.mark.parametrize("two_saves", [False, True])
def test_insertion_at_the_original_position_of_a_moved_correction(turn, two_saves):
    before = "Hi team,\nThe kickoff is Monday.\nAgenda: budget.\nThanks"
    moved = "Hi team,\nAgenda: budget.\nThanks\nThe kickoff is Tuesday."
    turn.save(before)
    turn.request()
    if two_saves:
        turn.save(before.replace("Monday", "Tuesday"))
    revision = turn.save(moved)
    turn.run(turn.write(before + "\nThe kickoff is Tuesday."))
    turn.unchanged(revision)
    turn.conflict("Hi team,\nAgenda: budget.", REMOVAL)


def test_manual_undo_leaves_no_change_to_protect(turn):
    turn.request()
    turn.save("16\nB")
    turn.save("20\nB")
    assert turn.run(turn.write("12\nB"))["changeset"]["status"] == "applied"
    assert turn.head()["content"] == "12\nB"


@pytest.mark.parametrize("removal_first", [True, False])
def test_first_conflict_selects_message(turn, removal_first):
    turn.save("A\nB\nC\nD")
    turn.request()
    revision = turn.save("A\nC\nX" if removal_first else "X\nB\nD")
    turn.run(turn.write("A\nB\nC\nD"))
    turn.unchanged(revision)
    turn.conflict("A\nC\nX" if removal_first else "X\nB\nD", REMOVAL if removal_first else MESSAGE)


@pytest.mark.parametrize("payload", [{}, {"revisions": [dict(artifact_id="file")]}])
def test_incomplete_change_history_has_a_sanitized_error(payload):
    from app.services.candidate_workspace_turn.edit_conflict import event_positions
    from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError

    with pytest.raises(CandidateWorkspaceAssistantTurnError, match="^assistant_turn_state_malformed$"):
        event_positions([{"event_type": "changeset_applied", "stream_position": 1, "payload": payload}])


@pytest.mark.parametrize("prior", ["participant", "assistant"])
def test_skip_history_for_a_base_that_predates_the_request(turn, monkeypatch, prior):
    from uuid import UUID
    from app.services.candidate_workspace_turn.edit_conflict import event_positions

    if prior == "participant":
        turn.save("16\nB")
    else:
        turn.request()
        assert turn.run(turn.write("16\nB"))["changeset"]["status"] == "applied"
    turn.request()
    request = workspace_service.get_message(turn.message_id)
    artifact = workspace_service.get_artifact(turn.file)
    positions = event_positions(session_repository.list_events(UUID(turn.session_id)))
    monkeypatch.setattr(session_repository, "list_events", lambda *_: pytest.fail("read session events"))
    monkeypatch.setattr(workspace_service, "list_revisions", lambda *a, **k: pytest.fail("read file history"))
    check_participant_edits(request, (_operation(artifact, "12\nB"),), positions)


def test_repeated_inline_run_in_one_text_element(turn):
    def inline(text):
        return "".join(f"<strong>{letter}</strong>" for letter in text)

    before = "A" * 4 + "B" * 13
    saved = inline("A" * 5 + "B" * 12)
    head = manual_output(turn, f'<p data-id="p1">{inline(before)}</p>', {
        "kind": "set_text", "id": "p1", "expected_text": before, "html": saved,
    })
    proposed = head["content"].replace(saved, inline("A" * 4 + "C" + "B" * 12))
    turn.run(turn.write(proposed))
    turn.unchanged(head["revision_id"])
    assert turn.results[-1]["error_code"] == "saved_edit_conflict"


@pytest.mark.parametrize("tool", ["edit", "write"])
@pytest.mark.parametrize("target", ["edited", "other"])
@pytest.mark.parametrize("space", ["", " "])
def test_identical_inline_text_belongs_to_its_own_paragraph(turn, tool, target, space):
    other = '<p data-id="p1"><strong>Keep.</strong></p>'
    edited = '<p data-id="p2"><strong>Keep.</strong></p>'
    original = other + space + edited
    head = manual_output(turn, other + space + edited.replace("Keep.", "Original."), {
        "kind": "set_text", "id": "p2", "expected_text": "Original.", "html": "<strong>Keep.</strong>",
    })
    replacement = other.replace("<strong>", "<em>Extra.</em><strong>")
    if target == "other":
        replacement += space + edited
    proposed = head["content"].replace(original, replacement)
    assert proposed != head["content"]
    if tool == "edit":
        change = {"path": OUTPUT, "base_revision_id": head["revision_id"],
                  "old_text": original, "new_text": replacement}
        reply = response(call("edit", {**NOTE, "changes": [change]}, "edit"))
    else:
        reply = turn.write(proposed)
    turn.run(reply)
    if target == "other":
        assert turn.head()["content"] == proposed
    else:
        turn.unchanged(head["revision_id"])
        assert turn.results[-1]["error_code"] == "saved_edit_conflict"


@pytest.mark.parametrize(("after", "inserted"), [
    (False, SECOND), (True, SECOND.replace("Second.", "After.")), (True, SECOND.replace("p2", "p4")),
])
def test_inserting_beside_a_replacement_is_independent_of_the_inserted_id(turn, after, inserted):
    head = manual_output(turn, FIRST + SECOND + THIRD,
                         {"kind": "delete_element", "id": "p2"},
                         {"kind": "insert_sibling", "after_id": "p1", "id": "pnew", "html": "New."})
    new = '<p data-id="pnew">New.</p>'
    assert FIRST + new + THIRD in head["content"]
    proposed = head["content"].replace(new, new + inserted if after else inserted + new)
    result = turn.run(turn.write(proposed))
    assert result["kind"] == "change_set"
    assert turn.head()["content"] == proposed
