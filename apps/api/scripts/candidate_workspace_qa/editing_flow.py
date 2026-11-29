from __future__ import annotations

from app.services.candidate_workspace import workspace_service
from scripts.candidate_workspace_qa.browser_controls import (
    _click_exact,
    _click_last_exact,
    _fill_exact,
    _removed_workspace_copy_hidden,
    _wait_for_control,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.file_viewer import (
    _active_file_mode_is,
    _conversation_scroll_is_preserved,
    _mark_conversation_scroll,
    _textbox_value_is,
    _visible_element_width,
)
from scripts.candidate_workspace_qa.polling import (
    _wait_for_artifact_revision,
)


def _check_output_editing(
    *,
    args,
    browser,
    browser_checks,
    output_artifact,
    proposal_alternative,
):
    applied_details_snapshot = _wait_for_control(
        browser,
        name="View details",
        role="button",
        step="applied_changeset_details",
    )
    _click_exact(
        browser,
        applied_details_snapshot,
        name="View details",
        step="applied_changeset_details_open",
    )
    output_open_name = f"Open {output_artifact['title']}"
    output_list_snapshot = _wait_for_snapshot(
        browser,
        [output_open_name],
        step="output_file_row",
    )
    scroll_marked = _mark_conversation_scroll(browser)
    _click_last_exact(
        browser,
        output_list_snapshot,
        name=output_open_name,
        step="output_file_open",
    )
    output_preview = _wait_for_snapshot(
        browser,
        ["Close file", "Output", "Ask the AI Assistant"],
        step="output_file_preview",
    )
    browser_checks["output_preview"] = True
    browser_checks["conversation_visible_with_file"] = "Ask the AI Assistant" in output_preview.screen
    browser_checks["conversation_scroll_preserved"] = scroll_marked and _conversation_scroll_is_preserved(browser)
    browser_checks["visible_provenance_hidden"] = _removed_workspace_copy_hidden(output_preview.screen)
    browser_checks["preview_first"] = (
        _active_file_mode_is(browser, "Preview")
        and any(
            control.name == "Source" and control.role == "tab" and not control.disabled
            for control in output_preview.controls
        )
        and any(
            control.name == "History" and control.role == "tab" and not control.disabled
            for control in output_preview.controls
        )
    )
    initial_active_file_width = _visible_element_width(
        browser,
        '[data-testid="cowork-file-viewer"]',
    )
    active_resize_snapshot = browser.snapshot()
    active_resize_node = next(
        (
            node
            for node in active_resize_snapshot.nodes
            if node.role == "separator" and node.name == "Resize file navigator and active file" and node.ref
        ),
        None,
    )
    if active_resize_node is not None:
        browser.act(["click", active_resize_node.ref])
        for _ in range(4):
            browser.act(["press", "ArrowLeft"])
    resized_active_file_width = _visible_element_width(
        browser,
        '[data-testid="cowork-file-viewer"]',
    )
    browser_checks["active_file_divider_resized"] = bool(
        initial_active_file_width is not None
        and resized_active_file_width is not None
        and abs(resized_active_file_width - initial_active_file_width) >= 8
    )

    source_tab_snapshot = _wait_for_control(
        browser,
        name="Source",
        role="tab",
        step="output_source_tab",
    )
    _click_exact(
        browser,
        source_tab_snapshot,
        name="Source",
        role="tab",
        step="output_source_tab_open",
    )
    output_source_name = f"Source for {output_artifact['title']}"
    output_before_manual_save = workspace_service.get_artifact(str(output_artifact["artifact_id"]))
    before_manual_revision = output_before_manual_save["latest_revision"]
    manual_content = f"{before_manual_revision['content']}\nCandidate manual Save verified in live QA."
    source_editor_snapshot = _wait_for_control(
        browser,
        name=output_source_name,
        role="textbox",
        step="output_source_editor",
    )
    _fill_exact(
        browser,
        source_editor_snapshot,
        name=output_source_name,
        text=manual_content,
        step="output_source_manual_fill",
    )
    save_snapshot = _wait_for_control(
        browser,
        name="Save (Ctrl+S or Cmd+S)",
        role="button",
        step="output_source_manual_save",
    )
    _click_exact(
        browser,
        save_snapshot,
        name="Save (Ctrl+S or Cmd+S)",
        step="output_source_manual_save",
    )
    manually_saved = _wait_for_artifact_revision(
        str(output_artifact["artifact_id"]),
        content=manual_content,
        minimum_revision_number=int(before_manual_revision["revision_number"]) + 1,
    )
    manual_revision = manually_saved["latest_revision"]
    _wait_for_snapshot(
        browser,
        [f"Saved as revision {manual_revision['revision_number']}"],
        step="output_source_manual_saved",
    )
    browser_checks["source_save"] = (
        manual_revision.get("created_by_actor") == "candidate"
        and manual_revision.get("created_by_subject") == args.candidate_id
        and manual_revision.get("creation_reason") == "candidate_save"
    )

    keyboard_content = f"{manual_content}\nCandidate keyboard Save verified."
    keyboard_editor_snapshot = _wait_for_control(
        browser,
        name=output_source_name,
        role="textbox",
        step="output_source_keyboard_editor",
    )
    _fill_exact(
        browser,
        keyboard_editor_snapshot,
        name=output_source_name,
        text=keyboard_content,
        step="output_source_keyboard_fill",
    )
    browser.act(["press", "Control+s"])
    keyboard_saved = _wait_for_artifact_revision(
        str(output_artifact["artifact_id"]),
        content=keyboard_content,
        minimum_revision_number=int(manual_revision["revision_number"]) + 1,
    )
    keyboard_revision = keyboard_saved["latest_revision"]
    browser_checks["keyboard_save"] = (
        keyboard_revision.get("created_by_actor") == "candidate"
        and keyboard_revision.get("creation_reason") == "candidate_save"
    )

    conflict_draft = f"{keyboard_content}\nCandidate conflict draft preserved."
    conflict_editor_snapshot = _wait_for_control(
        browser,
        name=output_source_name,
        role="textbox",
        step="output_source_conflict_editor",
    )
    _fill_exact(
        browser,
        conflict_editor_snapshot,
        name=output_source_name,
        text=conflict_draft,
        step="output_source_conflict_fill",
    )
    external_content = f"{keyboard_content}\nConcurrent saved version."
    external_revision = workspace_service.append_revision(
        artifact_id=str(output_artifact["artifact_id"]),
        base_revision_id=str(keyboard_saved["latest_revision_id"]),
        content=external_content,
        created_by_actor="system",
        metadata={"source": "candidate_workspace_inline_live_qa_conflict"},
    )
    conflict_save_snapshot = _wait_for_control(
        browser,
        name="Save (Ctrl+S or Cmd+S)",
        role="button",
        step="output_source_conflict_save",
    )
    _click_exact(
        browser,
        conflict_save_snapshot,
        name="Save (Ctrl+S or Cmd+S)",
        step="output_source_conflict_save",
    )
    conflict_snapshot = _wait_for_snapshot(
        browser,
        ["Your draft", "Latest saved version", "Return to editor", "Load latest"],
        step="output_source_conflict",
    )
    browser_checks["conflict_preserves_draft"] = (
        _textbox_value_is(
            browser,
            name="Conflicting draft",
            value=conflict_draft,
        )
        and _textbox_value_is(
            browser,
            name="Latest saved content",
            value=external_content,
        )
        and workspace_service.get_artifact(str(output_artifact["artifact_id"]))["latest_revision_id"]
        == external_revision["latest_revision_id"]
    )
    returned_editor = _click_exact(
        browser,
        conflict_snapshot,
        name="Return to editor",
        step="output_source_conflict_return",
    )
    if not _textbox_value_is(
        browser,
        name=output_source_name,
        value=conflict_draft,
    ):
        raise RuntimeError("conflict return did not preserve the candidate draft")
    _click_exact(
        browser,
        returned_editor,
        name="Retry Save (Ctrl+S or Cmd+S)",
        step="output_source_conflict_retry",
    )
    conflict_retry_snapshot = _wait_for_snapshot(
        browser,
        ["Your draft", "Latest saved version", "Load latest"],
        step="output_source_conflict_retry_result",
    )
    _click_exact(
        browser,
        conflict_retry_snapshot,
        name="Load latest",
        step="output_source_conflict_load_latest",
    )

    cancelled_content = f"{external_content}\nThis line must be cancelled."
    cancel_editor_snapshot = _wait_for_control(
        browser,
        name=output_source_name,
        role="textbox",
        step="output_source_cancel_editor",
    )
    _fill_exact(
        browser,
        cancel_editor_snapshot,
        name=output_source_name,
        text=cancelled_content,
        step="output_source_cancel_fill",
    )
    cancel_snapshot = _wait_for_control(
        browser,
        name="Cancel",
        role="button",
        step="output_source_cancel",
    )
    _click_exact(
        browser,
        cancel_snapshot,
        name="Cancel",
        step="output_source_cancel",
    )
    browser_checks["cancel_restores_saved"] = (
        _textbox_value_is(
            browser,
            name=output_source_name,
            value=external_content,
        )
        and workspace_service.get_artifact(str(output_artifact["artifact_id"]))["latest_revision"]["content"]
        == external_content
    )

    dirty_switch_content = f"{external_content}\nUnsaved switch guard."
    dirty_editor_snapshot = _wait_for_control(
        browser,
        name=output_source_name,
        role="textbox",
        step="output_source_dirty_switch_editor",
    )
    _fill_exact(
        browser,
        dirty_editor_snapshot,
        name=output_source_name,
        text=dirty_switch_content,
        step="output_source_dirty_switch_fill",
    )
    other_output_open_name = f"Open {proposal_alternative['title']}"
    dirty_switch_snapshot = _wait_for_control(
        browser,
        name=other_output_open_name,
        role="button",
        step="output_source_dirty_switch_target",
    )
    _click_exact(
        browser,
        dirty_switch_snapshot,
        name=other_output_open_name,
        step="output_source_dirty_switch_target",
    )
    dirty_prompt_snapshot = _wait_for_snapshot(
        browser,
        ["Discard unsaved changes?", "Keep editing", "Discard changes and open file"],
        step="output_source_dirty_switch_prompt",
    )
    _click_exact(
        browser,
        dirty_prompt_snapshot,
        name="Keep editing",
        step="output_source_dirty_switch_keep",
    )
    browser_checks["dirty_file_switch_guard"] = _textbox_value_is(
        browser,
        name=output_source_name,
        value=dirty_switch_content,
    )
    post_guard_snapshot = _wait_for_control(
        browser,
        name="Cancel",
        role="button",
        step="output_source_dirty_switch_cancel",
    )
    _click_exact(
        browser,
        post_guard_snapshot,
        name="Cancel",
        step="output_source_dirty_switch_cancel",
    )

    return output_open_name, keyboard_revision
