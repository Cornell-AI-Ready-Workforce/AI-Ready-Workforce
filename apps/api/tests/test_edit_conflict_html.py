"""Protect saved elements across Assistant proposals, using canonical revisions."""

import pytest
from output_html_helpers import doc
from test_deck_html import deck

from app.content.formats import canonical_write
from app.core.deck_html_operations import apply_ops as deck_ops
from app.core.output_html_operations import apply_ops
from app.services.candidate_workspace_turn import edit_conflict


def check(monkeypatch, before, saved, proposed, *, mode="output_html_v1", restore=False):
    metadata = {"path": "outputs/draft.html"}
    if mode:
        metadata["content_mode"] = mode
    history = [saved, before, saved] if restore else [before, saved]
    revisions = [
        dict(revision_id=str(i), content=value, metadata=metadata,
             created_by_actor="candidate" if i == len(history) - 1 else "ai_assistant")
        for i, value in enumerate(history)
    ]
    monkeypatch.setattr(edit_conflict.workspace_service, "list_revisions", lambda *a, **k: revisions)
    head = revisions[-1]["revision_id"]
    positions = edit_conflict.event_positions([
        dict(event_type="workspace_message_appended", payload={"message_id": "request"}, stream_position=1),
        dict(event_type="artifact_revision_restored" if restore else "artifact_revision_saved",
             payload={"revision_id": head}, stream_position=2),
    ])
    content, _ = canonical_write(proposed, metadata)
    operation = dict(operation_type="update_artifact", target_artifact_id="file", base_revision_id=head,
                     operation_payload={"content": content, "metadata": metadata})
    edit_conflict.check_participant_edits({"message_id": "request", "session_id": "session"}, (operation,), positions)


def paragraph(number, text):
    return f'<p data-id="p{number}">{text}</p>'


@pytest.mark.parametrize("mode,wrap,comment", [
    ("output_html_v1", doc, "<!-- <p>prior</p> -->"),
    ("deck_html_v1", deck, ""),
])
def test_restored_inline_text_cannot_be_taken_from_a_sibling(monkeypatch, mode, wrap, comment):
    body = comment + "<strong>Keep.</strong>"
    first, second = paragraph(1, body), paragraph(2, body)
    metadata = {"content_mode": mode}
    previous, _ = canonical_write(wrap(first + second), metadata)
    before, _ = canonical_write(previous.replace(second, second.replace("Keep.", "Original.")), metadata)
    restored, _ = canonical_write(previous, metadata)
    adjacent = restored.replace(first, paragraph(1, comment + "<em>Extra.</em><strong>Keep.</strong>"))
    check(monkeypatch, before, restored, adjacent, mode=mode, restore=True)
    with pytest.raises(edit_conflict.ParticipantEditConflict) as refusal:
        check(monkeypatch, before, restored, adjacent.replace(second, ""), mode=mode, restore=True)
    assert refusal.value.result["saved_text"] == second
    diff = refusal.value.result["user_diff"]
    assert diff.endswith(f'\n-{second.replace("Keep.", "Original.")}\n+{second}')
    assert 'data-id="p1"' not in diff


@pytest.mark.parametrize("space", ["\u00a0", "\u2003"])
def test_unicode_separator_keeps_neighbors_independent(monkeypatch, space):
    before = apply_ops(doc(paragraph(1, "First.") + space + paragraph(2, "Old.")), []).decode()
    saved = apply_ops(before, [{"kind": "set_text", "id": "p2", "expected_text": "Old.", "html": "New."}]).decode()
    check(monkeypatch, before, saved, saved.replace("First.", "Updated."))
    with pytest.raises(edit_conflict.ParticipantEditConflict):
        check(monkeypatch, before, saved, before)


@pytest.mark.parametrize("wrap,apply", [(deck, deck_ops), (doc, apply_ops)])
def test_versioned_root_without_mode_still_protects_a_saved_element(monkeypatch, wrap, apply):
    first = paragraph(1, "<strong>Keep.</strong>")
    before = apply(wrap(first + paragraph(2, "<strong>Old.</strong>")), []).decode()
    saved = apply(before, [{"kind": "set_text", "id": "p2", "expected_text": "Old.",
                            "html": "<strong>Keep.</strong>"}]).decode()
    # Files saved as plain HTML need not use the serializer's tag casing.
    before = before.replace("</html>", "</HTML>")
    saved = saved.replace("</html>", "</HTML>")
    adjacent = saved.replace(first, first.replace("<strong>", "<em>Extra.</em><strong>"))
    check(monkeypatch, before, saved, adjacent, mode=None)
    with pytest.raises(edit_conflict.ParticipantEditConflict):
        check(monkeypatch, before, saved, adjacent.replace(paragraph(2, "<strong>Keep.</strong>"), ""), mode=None)


def test_row_id_and_comment_do_not_determine_overlap(monkeypatch):
    first = '<tr data-id="first"><td data-id="c1"><!-- <tr data-id="row"> -->First.</td></tr>'
    row = '<tr data-id="row"><td data-id="c2">Second.</td></tr>'
    before = apply_ops(doc(f"<table><tbody>{first}{row}</tbody></table>"), []).decode()
    saved = apply_ops(before, [
        {"kind": "delete_row", "id": "row"},
        {"kind": "insert_row", "after_id": "first", "id": "new", "cells": [{"id": "c3", "html": "Other."}]},
    ]).decode()
    replacement = row.replace("c2", "fresh")
    proposed = saved.replace("</tbody>", replacement + "</tbody>")
    check(monkeypatch, before, saved, proposed.replace('data-id="row"><td', 'data-id="another"><td'))
    check(monkeypatch, before, saved, proposed)
    with pytest.raises(edit_conflict.ParticipantEditConflict):
        check(monkeypatch, before, saved, saved.replace("Other.", "Changed."))


def test_comment_in_an_edited_neighbor_does_not_restore_a_deleted_element(monkeypatch):
    before = apply_ops(doc(paragraph(1, "First.") + paragraph(2, "Removed.") + paragraph(3, "Third.")), []).decode()
    saved = apply_ops(before, [{"kind": "delete_element", "id": "p2"}]).decode()
    check(monkeypatch, before, saved, saved.replace("First.", 'Updated.<!-- <p data-id="p2"> -->'))


@pytest.mark.parametrize("mode,wrap", [("output_html_v1", doc), ("deck_html_v1", deck)])
def test_deleted_text_in_another_position_with_a_new_id(monkeypatch, mode, wrap):
    first, last = paragraph(1, "First."), paragraph(3, "Last.")
    room = "<strong>Room:</strong> B2."
    before, _ = canonical_write(wrap(first + paragraph(2, room) + last), {"content_mode": mode})
    saved = before.replace(paragraph(2, room), "")
    proposed = saved.replace(first, paragraph(4, room) + first)
    check(monkeypatch, before, saved, proposed, mode=mode)
    with pytest.raises(edit_conflict.ParticipantEditConflict) as conflict:
        check(monkeypatch, before, saved, before.replace('"p2"', '"p4"'), mode=mode)
    assert conflict.value.result["saved_text"] == first + "\n" + last
    check(monkeypatch, before, saved, proposed.replace("B2.", "C3."), mode=mode)
    # A surviving copy elsewhere makes no difference to the ranges.
    tail = last + paragraph(5, room)
    check(monkeypatch, before.replace(last, tail), saved.replace(last, tail), proposed.replace(last, tail), mode=mode)


def test_quoted_version_marker_does_not_merge_lines_in_a_text_example(monkeypatch):
    before = '<html><!-- data-doc-version="1" --><body><p data-id="a">First.\nSecond.</p></body></html>'
    saved = before.replace("Second.", "Updated.")
    check(monkeypatch, before, saved, saved.replace("First.", "Changed."), mode=None)
