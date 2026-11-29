from __future__ import annotations

import time
from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import (
    session_repository,
)
from scripts.candidate_workspace_qa.browser_controls import (
    _capture,
    _click_exact,
    _removed_workspace_copy_hidden,
    _single_composer_only,
    _time_remaining_visible,
    _wait_for_control,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.browser_flows import (
    _link_deliverable,
    _open_deliverable_dialog,
    _selection_controls_are_scoped,
    _submit_dialog_visible,
    _wait_for_selection_state,
)
from scripts.candidate_workspace_qa.file_viewer import (
    _visible_element_width,
)
from scripts.candidate_workspace_qa.polling import (
    _event_counts,
    _wait_for_selection_projection,
)


def _check_initial_selection(
    *,
    args,
    browser,
    browser_checks,
    screenshot_dir,
    screenshots,
    selection_fixture,
    session_id,
    start_url,
):
    snapshot = browser.goto(start_url)
    launch_controls = [
        control
        for control in getattr(snapshot, "controls", ())
        if control.name == "Start assessment" and control.role == "button" and not control.disabled
    ]
    if launch_controls:
        _click_exact(
            browser,
            snapshot,
            name="Start assessment",
            step="candidate_launch",
        )
    snapshot = _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="inline_cowork_workspace",
        timeout_seconds=30.0,
    )
    source_artifact = next(
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact.get("status") in {"source", "read_only"}
    )
    proposal_original, proposal_alternative = selection_fixture["slots"]["proposal_summary"]
    kickoff_output = selection_fixture["slots"]["kickoff_email"][0]
    output_artifact = kickoff_output
    snapshot = _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="workspace_ready",
    )
    browser_checks["page_loaded"] = "/session/" in (browser.current_url() or "")
    browser_checks["files_activity_visible"] = all(
        text in snapshot.screen for text in ("Files & activity", "Outputs", "Sources")
    )
    browser_checks["time_remaining_visible"] = _time_remaining_visible(snapshot.screen)
    browser_checks["removed_workspace_copy_hidden"] = _removed_workspace_copy_hidden(snapshot.screen)
    browser_checks["single_composer_only"] = _single_composer_only(snapshot)
    choices = _open_deliverable_dialog(browser, label="Proposal summary", linked=False)
    browser_checks["eligible_outputs_only_selectable"] = _selection_controls_are_scoped(
        choices,
        expected_names=[str(proposal_original["title"]), str(proposal_alternative["title"])],
        forbidden_artifact_titles=[
            str(source_artifact["title"]),
            str(selection_fixture["generated_evidence"]["title"]),
        ],
    )
    _click_exact(browser, choices, name="Cancel", step="inspect_choices_close")
    _capture(
        browser,
        screenshot_dir / "01-inline-workspace.png",
        screenshots,
    )
    initial_file_pane_width = _visible_element_width(
        browser,
        '[aria-label="Files & activity"]',
    )
    resize_snapshot = browser.snapshot()
    resize_node = next(
        (
            node
            for node in resize_snapshot.nodes
            if node.role == "separator" and node.name == "Resize conversation and files" and node.ref
        ),
        None,
    )
    if resize_node is not None:
        browser.act(["click", resize_node.ref])
        for _ in range(4):
            browser.act(["press", "ArrowLeft"])
    resized_file_pane_width = _visible_element_width(
        browser,
        '[aria-label="Files & activity"]',
    )
    browser_checks["divider_resized"] = bool(
        initial_file_pane_width is not None
        and resized_file_pane_width is not None
        and abs(resized_file_pane_width - initial_file_pane_width) >= 8
    )

    _link_deliverable(browser, label="Proposal summary", filename=str(proposal_original["title"]), linked=False)
    _wait_for_selection_projection(
        session_id,
        tenant_id=args.tenant_id,
        expected={
            "proposal_summary": str(proposal_original["artifact_id"]),
        },
    )
    _link_deliverable(browser, label="Proposal summary", filename=str(proposal_alternative["title"]), linked=True)
    replaced_progress = _wait_for_selection_projection(
        session_id,
        tenant_id=args.tenant_id,
        expected={
            "proposal_summary": str(proposal_alternative["artifact_id"]),
        },
    )
    proposal_selection_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
        and event.get("payload", {}).get("deliverable_key") == "proposal_summary"
    ]
    browser_checks["selection_replacement_atomic"] = (
        sum(
            row.get("selected_artifact_id") is not None for row in replaced_progress if row["key"] == "proposal_summary"
        )
        == 1
        and [event["payload"]["artifact_id"] for event in proposal_selection_events]
        == [
            str(proposal_original["artifact_id"]),
            str(proposal_alternative["artifact_id"]),
        ]
        and _wait_for_selection_state(
            browser,
            selected={"proposal_summary": str(proposal_alternative["title"]), "kickoff_email": None},
        )
    )

    incomplete_snapshot = _wait_for_control(
        browser,
        name="Submit",
        role="button",
        step="incomplete_submit_attempt",
    )
    _click_exact(
        browser,
        incomplete_snapshot,
        name="Submit",
        step="incomplete_submit_attempt",
    )
    time.sleep(0.25)
    browser_checks["incomplete_submit_blocked"] = (
        not _submit_dialog_visible(browser) and _event_counts(session_id).get("session_submitted", 0) == 0
    )
    fallback = _wait_for_snapshot(
        browser,
        ["Select the artifact to submit as your Kickoff email"],
        step="incomplete_link_dialog",
    )
    browser_checks["incomplete_submit_opens_link_dialog"] = True
    _click_exact(browser, fallback, name="Cancel", step="cancel_incomplete_submit")

    return source_artifact, proposal_alternative, kickoff_output, output_artifact


def _check_selected_submission(
    *,
    args,
    browser,
    browser_checks,
    kickoff_output,
    proposal_alternative,
    screenshot_dir,
    screenshots,
    session_id,
):
    _link_deliverable(browser, label="Kickoff email", filename=str(kickoff_output["title"]), linked=False)
    selected_by_key = {
        "proposal_summary": str(proposal_alternative["artifact_id"]),
        "kickoff_email": str(kickoff_output["artifact_id"]),
    }
    _wait_for_selection_projection(
        session_id,
        tenant_id=args.tenant_id,
        expected=selected_by_key,
    )
    browser.act(["reload"])
    _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="selection_reload",
        timeout_seconds=30.0,
    )
    _wait_for_selection_projection(
        session_id,
        tenant_id=args.tenant_id,
        expected=selected_by_key,
    )
    browser_checks["selection_reload_persistence"] = _wait_for_selection_state(
        browser,
        selected={
            "proposal_summary": str(proposal_alternative["title"]),
            "kickoff_email": str(kickoff_output["title"]),
        },
    )

    selected_submit_snapshot = _wait_for_control(
        browser,
        name="Submit",
        role="button",
        step="selected_submit_review",
    )
    _click_exact(
        browser,
        selected_submit_snapshot,
        name="Submit",
        step="selected_submit_review",
    )
    submission_review = _wait_for_snapshot(
        browser,
        [
            "Submit your deliverables?",
            "Proposal summary — proposal_summary_alternative.json",
            "Kickoff email — kickoff_email.md",
            "Keep working",
            "Submit now",
        ],
        step="selected_submit_confirmation",
    )
    browser_checks["selected_confirmation_mappings"] = _submit_dialog_visible(browser)
    _capture(
        browser,
        screenshot_dir / "03-selected-deliverables-confirmation.png",
        screenshots,
    )
    _click_exact(
        browser,
        submission_review,
        name="Keep working",
        step="submit_deliverables_cancel",
    )
    _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="conversation_after_submit_cancel",
    )
    browser_checks["submission_cancelled_without_submit"] = _event_counts(session_id).get("session_submitted", 0) == 0
