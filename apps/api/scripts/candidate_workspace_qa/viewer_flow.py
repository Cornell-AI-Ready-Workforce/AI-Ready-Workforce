from __future__ import annotations

import json
from app.services.candidate_workspace import workspace_service
from scripts.candidate_workspace_qa.browser_controls import (
    _capture,
    _click_exact,
    _enabled_control_exact,
    _focus_control,
    _wait_for_control,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.browser_flows import (
    _expand_source_folders,
)
from scripts.candidate_workspace_qa.file_viewer import (
    _reopen_files,
    _strict_html_preview_isolated,
    _wait_for_active_element_name,
)
from scripts.candidate_workspace_qa.polling import (
    _wait_for_artifact_revision,
    _wait_for_event,
)


def _check_file_viewers(
    *,
    browser,
    browser_checks,
    keyboard_revision,
    kickoff_output,
    output_artifact,
    output_open_name,
    screenshot_dir,
    screenshots,
    selection_fixture,
    session_id,
    source_artifact,
):
    history_tab_snapshot = _wait_for_control(
        browser,
        name="History",
        role="tab",
        step="output_history_tab",
    )
    _click_exact(
        browser,
        history_tab_snapshot,
        name="History",
        role="tab",
        step="output_history_tab_open",
    )
    _wait_for_snapshot(
        browser,
        ["You", "Manual save", f"Revision {keyboard_revision['revision_number']}"],
        step="output_history_attribution",
    )
    browser_checks["history_attribution"] = True
    message_chip_snapshot = _wait_for_control(
        browser,
        name=output_open_name,
        role="button",
        step="output_message_chip",
    )
    _click_exact(
        browser,
        message_chip_snapshot,
        name=output_open_name,
        step="output_message_chip_open",
    )
    _wait_for_snapshot(
        browser,
        ["Close file", str(output_artifact["title"]), "Ask the AI Assistant"],
        step="output_message_chip_viewer",
    )
    browser_checks["message_chip_open"] = True
    _capture(
        browser,
        screenshot_dir / "04-output-viewer.png",
        screenshots,
    )
    browser.act(["press", "Escape"])
    _wait_for_control(
        browser,
        name="Files",
        role="button",
        step="output_preview_escape",
    )
    browser_checks["escape_focus_restore"] = _wait_for_active_element_name(
        browser,
        expected_name="Files",
    )
    _reopen_files(browser, step="output_file_reopen")
    _wait_for_snapshot(
        browser,
        ["Close file", str(output_artifact["title"]), "Ask the AI Assistant"],
        step="output_file_reopened",
    )
    browser_checks["close_reopen_round_trip"] = True

    source_open_name = f"Open {source_artifact['title']}"
    source_path = str(source_artifact["latest_revision"]["metadata"].get("path") or source_artifact["title"])
    _expand_source_folders(browser, path=source_path)
    source_list_snapshot = _wait_for_control(
        browser,
        name=source_open_name,
        role="button",
        step="source_file_row",
    )
    _click_exact(
        browser,
        source_list_snapshot,
        name=source_open_name,
        step="source_file_open",
    )
    source_preview = _wait_for_snapshot(
        browser,
        [
            "Close file",
            "Source",
            "Source · read only",
            "synthetic intake note",
            "Ask the AI Assistant",
        ],
        step="source_file_preview",
    )
    browser_checks["source_preview"] = True
    browser_checks["source_read_only"] = not any(
        control.name == "Source" and control.role == "tab" for control in source_preview.controls
    )
    _click_exact(
        browser,
        source_preview,
        name="Close file",
        step="source_viewer_close",
    )
    _wait_for_control(
        browser,
        name="Files",
        role="button",
        step="conversation_after_source",
    )
    browser_checks["close_focus_restore"] = _wait_for_active_element_name(
        browser,
        expected_name="Files",
    )
    _reopen_files(browser, step="source_file_reopen_for_viewer_matrix")

    viewer_expectations = {
        "markdown": (
            ["File viewer QA", "Conversation stays visible", "Markdown", "Rendered", "const viewerReady = true"],
            "markdown.png",
        ),
        "csv": (
            ["owner", "status", "Finance", "Reviewed, matched", "Complete"],
            "csv.png",
        ),
        "text": (
            ["CHECKLIST", "preserve indentation", "line three"],
            "text.png",
        ),
        "html": (
            ["viewer_report.html", "Preview", "Source · read only"],
            "html-sandboxed-preview.png",
        ),
    }
    viewer_items = list(selection_fixture["viewer_artifacts"].items())
    for viewer_index, (file_kind, viewer_artifact) in enumerate(viewer_items):
        viewer_path = str(viewer_artifact["latest_revision"]["metadata"]["path"])
        _expand_source_folders(browser, path=viewer_path)
        viewer_open_name = f"Open {viewer_artifact['title']}"
        viewer_list_snapshot = _wait_for_control(
            browser,
            name=viewer_open_name,
            role="button",
            step=f"{file_kind}_file_row",
        )
        if file_kind == "markdown":
            viewer_control = _enabled_control_exact(
                viewer_list_snapshot,
                name=viewer_open_name,
                role="button",
                step="markdown_file_keyboard_target",
            )
            _focus_control(browser, viewer_control)
            browser.act(["press", "Enter"])
        else:
            _click_exact(
                browser,
                viewer_list_snapshot,
                name=viewer_open_name,
                step=f"{file_kind}_file_open",
            )
        expected_text, screenshot_name = viewer_expectations[file_kind]
        viewer_snapshot = _wait_for_snapshot(
            browser,
            ["Close file", "Ask the AI Assistant", *expected_text],
            step=f"{file_kind}_file_viewer",
        )
        check_name = {
            "markdown": "markdown_file_viewer",
            "csv": "csv_file_viewer",
            "text": "text_file_viewer",
            "html": "html_sandboxed_preview",
        }[file_kind]
        browser_checks[check_name] = (
            _strict_html_preview_isolated(
                browser,
                title=str(viewer_artifact["title"]),
            )
            if file_kind == "html"
            else True
        )
        _capture(
            browser,
            screenshot_dir / screenshot_name,
            screenshots,
        )
        if file_kind == "markdown":
            browser.act(["press", "Escape"])
            browser_checks["keyboard_open_close_round_trip"] = _wait_for_active_element_name(
                browser,
                expected_name="Files",
            )
        else:
            _click_exact(
                browser,
                viewer_snapshot,
                name="Close file",
                step=f"{file_kind}_viewer_close",
            )
        if viewer_index < len(viewer_items) - 1:
            _reopen_files(
                browser,
                step=f"{file_kind}_viewer_reopen_files",
            )

    # Restore through History, then verify the append and every old revision.
    target = workspace_service.get_artifact(str(kickoff_output["artifact_id"]))
    history_before = workspace_service.list_revisions(str(target["artifact_id"]))
    restore_source = next(
        revision
        for revision in history_before
        if revision.get("content") is not None and revision["content"] != target["latest_revision"]["content"]
    )
    _reopen_files(browser, step="restore_reopen_files")
    target_row = _wait_for_control(browser, name=f"Open {target['title']}", role="button", step="restore_file")
    _click_exact(browser, target_row, name=f"Open {target['title']}", step="restore_file")
    history_tab = _wait_for_control(browser, name="History", role="tab", step="restore_history")
    _click_exact(browser, history_tab, name="History", role="tab", step="restore_history")
    _wait_for_snapshot(browser, ["Restore this version"], step="restore_control")
    revision_label = json.dumps(f"Revision {restore_source['revision_number']}")
    restored = browser._run(
        [
            "eval",
            f"""() => {{
          const row = Array.from(document.querySelectorAll('li')).find((item) =>
            Array.from(item.querySelectorAll('p')).some((label) => label.textContent === {revision_label}));
          const button = Array.from(row?.querySelectorAll('button') || []).find((item) =>
            item.textContent.trim() === 'Restore this version' && !item.disabled);
          if (!button) return 'RESTORE_CLICKED=false';
          button.click();
          return 'RESTORE_CLICKED=true';
        }}""",
        ]
    )
    if "RESTORE_CLICKED=true" not in restored.stdout:
        raise RuntimeError("restore control missing from the selected revision")
    restored_artifact = _wait_for_artifact_revision(
        str(target["artifact_id"]),
        content=restore_source["content"],
        minimum_revision_number=int(target["latest_revision"]["revision_number"]) + 1,
    )
    _wait_for_event(session_id, "artifact_revision_restored")
    history_after = workspace_service.list_revisions(str(target["artifact_id"]))
    browser_checks["restore_preserves_history"] = (
        len(history_after) == len(history_before) + 1
        and history_after[:-1] == history_before
        and restored_artifact["latest_revision"]["creation_reason"] == "candidate_restore"
    )
    browser.act(["reload"])
    _wait_for_snapshot(browser, ["Updated · 1 file"], step="applied_receipt_reload")
    browser_checks["reload_persistence"] = True
    _capture(browser, screenshot_dir / "05-restored-history.png", screenshots)
