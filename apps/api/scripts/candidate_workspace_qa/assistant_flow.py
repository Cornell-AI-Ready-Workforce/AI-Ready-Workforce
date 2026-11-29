from __future__ import annotations

from app.services.candidate_workspace import workspace_service
from app.repositories.runtime import (
    session_repository,
)
from scripts.candidate_workspace_qa.browser_controls import (
    _capture,
    _click_exact,
    _enabled_control_exact,
    _fill_exact,
    _wait_for_control,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.browser_flows import (
    _inline_decisions_absent,
    _request_change_in_browser,
    _retry_action_absent,
    _single_retry_action_in_main,
    _wait_for_completed_progress,
    _wait_for_selection_state,
)
from scripts.candidate_workspace_qa.fixtures import (
    _seed_retryable_assistant_failure,
)
from scripts.candidate_workspace_qa.integrity import (
    _assistant_reply_integrity,
    _assistant_retry_integrity,
)
from scripts.candidate_workspace_qa.polling import (
    _event_counts,
    _wait_for_event,
    _wait_for_selection_projection,
    _wait_for_workspace_message,
)


def _check_assistant_flow(
    *,
    args,
    browser,
    browser_checks,
    changeset_ids,
    proposal_alternative,
    screenshot_dir,
    screenshots,
    session_id,
):
    ask_text = "What evidence should I check before editing the kickoff email?"
    ask_snapshot = _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="ask_composer_before_mid_progress_capture",
    )
    ask_snapshot = _fill_exact(
        browser,
        ask_snapshot,
        name="Ask the AI Assistant",
        text=ask_text,
        step="ask_fill",
    )
    _enabled_control_exact(
        ask_snapshot,
        name="Send message",
        role="button",
        step="ask_submit",
    )
    browser.act(["press", "Enter"])
    assistant_message = _wait_for_workspace_message(
        session_id,
        role="assistant",
        min_count=1,
    )
    _wait_for_snapshot(
        browser,
        [ask_text, str(assistant_message["body"])],
        step="ask_response",
        timeout_seconds=30.0,
    )
    browser_checks["ask_flow"] = True

    retry_fixture = _seed_retryable_assistant_failure(
        session_id=session_id,
        candidate_id=args.candidate_id,
    )
    artifact_revisions_before_retry = {
        str(artifact["artifact_id"]): str(artifact["latest_revision_id"])
        for artifact in workspace_service.list_artifacts(session_id)
    }
    event_counts_before_retry = _event_counts(session_id)
    assistant_count_before_retry = sum(
        message.get("role") == "assistant" for message in workspace_service.list_messages(session_id)
    )
    browser.act(["reload"])
    retry_snapshot = _wait_for_snapshot(
        browser,
        [
            str(retry_fixture["request_body"]),
            "The AI Assistant couldn’t respond.",
            "Retry",
        ],
        step="assistant_failure_retry",
        timeout_seconds=30.0,
    )
    browser_checks["assistant_failure_retry_action"] = _single_retry_action_in_main(browser)
    _click_exact(
        browser,
        retry_snapshot,
        name="Retry",
        step="assistant_failure_retry_click",
    )
    retry_reply = _wait_for_workspace_message(
        session_id,
        role="assistant",
        min_count=assistant_count_before_retry + 1,
    )
    _wait_for_snapshot(
        browser,
        [str(retry_reply["body"]), "Retry requested."],
        step="assistant_failure_retry_response",
        timeout_seconds=30.0,
    )
    messages_after_retry = workspace_service.list_messages(session_id)
    events_after_retry = session_repository.list_events(session_id)
    conversation_after_retry = workspace_service.conversation_items(
        session_id,
        tenant_id=args.tenant_id,
    )["items"]
    browser_checks["assistant_failure_retry_integrity"] = _assistant_retry_integrity(
        messages=messages_after_retry,
        events=events_after_retry,
        conversation_items=conversation_after_retry,
        request_message_id=str(retry_fixture["request_message_id"]),
        failed_turn_id=str(retry_fixture["assistant_turn_id"]),
        candidate_id=args.candidate_id,
    ) and _retry_action_absent(browser)
    artifact_revisions_after_retry = {
        str(artifact["artifact_id"]): str(artifact["latest_revision_id"])
        for artifact in workspace_service.list_artifacts(session_id)
    }
    event_counts_after_retry = _event_counts(session_id)
    browser_checks["assistant_failure_retry_no_implicit_mutation"] = (
        artifact_revisions_after_retry == artifact_revisions_before_retry
        and event_counts_after_retry.get("changeset_created", 0)
        == event_counts_before_retry.get("changeset_created", 0)
        and event_counts_after_retry.get("changeset_applied", 0)
        == event_counts_before_retry.get("changeset_applied", 0)
    )

    proposal_instruction = "Update the kickoff email with a concise evidence reminder."
    _, proposal_to_apply = _request_change_in_browser(
        browser,
        session_id=session_id,
        instruction=proposal_instruction,
        excluded_ids=set(changeset_ids),
    )
    proposal_to_apply_id = str(proposal_to_apply["changeset_id"])
    changeset_ids.append(proposal_to_apply_id)
    browser_checks["request_review_in_conversation"] = _inline_decisions_absent(browser)
    browser_checks["agent_authored_change_applied"] = (
        proposal_to_apply.get("created_by_actor") == "assistant"
        and proposal_to_apply.get("status") == "applied"
        and proposal_to_apply.get("applied_at") is not None
        and proposal_to_apply.get("decided_at") is None
        and bool(proposal_to_apply.get("operations"))
        and all(
            operation.get("operation_type") != "update_artifact"
            or workspace_service.get_artifact(str(operation["target_artifact_id"]))["latest_revision"][
                "created_from_changeset_id"
            ]
            == proposal_to_apply_id
            for operation in proposal_to_apply.get("operations", [])
        )
    )
    assistant_count_before_follow_up = sum(
        message.get("role") == "assistant" for message in workspace_service.list_messages(session_id)
    )
    conversation_follow_up = "Explain which evidence supports this prepared change before I decide."
    follow_up_snapshot = _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="changeset_follow_up_composer",
    )
    _fill_exact(
        browser,
        follow_up_snapshot,
        name="Ask the AI Assistant",
        text=conversation_follow_up,
        step="changeset_follow_up_fill",
    )
    browser.act(["press", "Enter"])
    _wait_for_workspace_message(
        session_id,
        role="assistant",
        min_count=assistant_count_before_follow_up + 1,
    )
    # The durable message integrity check below validates the complete reply.
    # Browser evidence only needs a stable, distinctive sentence because
    # accessibility snapshots may normalize or split long rendered copy.
    follow_up_render_anchor = "Compare the saved change with intake_notes.md."
    _wait_for_snapshot(
        browser,
        [conversation_follow_up, follow_up_render_anchor],
        step="changeset_follow_up_response",
        timeout_seconds=30.0,
    )
    browser_checks["conversation_follow_up"] = True
    browser_checks["assistant_reply_integrity"] = _assistant_reply_integrity(
        messages=workspace_service.list_messages(session_id),
        events=session_repository.list_events(session_id),
        first_request_body=ask_text,
        follow_up_request_body=conversation_follow_up,
    )
    browser.act(["reload"])
    _wait_for_snapshot(
        browser,
        [
            "Updated · 1 file",
            ask_text,
            proposal_instruction,
            conversation_follow_up,
        ],
        step="proposal_reload",
        timeout_seconds=30.0,
    )
    _wait_for_event(session_id, "changeset_applied")
    applied_summary = str(proposal_to_apply["summary"])
    _wait_for_snapshot(
        browser,
        ["Updated · 1 file", applied_summary],
        step="changeset_applied_receipt",
    )
    browser_checks["applied_receipt"] = True
    browser_checks["applied_progress_summary"] = _wait_for_completed_progress(
        browser,
        session_id=session_id,
        expected_label=applied_summary,
    )
    partial_progress = _wait_for_selection_projection(
        session_id,
        tenant_id=args.tenant_id,
        expected={
            "proposal_summary": str(proposal_alternative["artifact_id"]),
        },
    )
    browser_checks["mid_progress_partial_selection"] = {
        str(row["key"]): row["selected_artifact_id"] for row in partial_progress
    } == {
        "proposal_summary": str(proposal_alternative["artifact_id"]),
        "kickoff_email": None,
    } and _wait_for_selection_state(
        browser,
        selected={"proposal_summary": str(proposal_alternative["title"]), "kickoff_email": None},
    )
    _capture(
        browser,
        screenshot_dir / "02-partial-deliverable-selection.png",
        screenshots,
    )
    _capture(
        browser,
        screenshot_dir / "03-inline-applied.png",
        screenshots,
    )
