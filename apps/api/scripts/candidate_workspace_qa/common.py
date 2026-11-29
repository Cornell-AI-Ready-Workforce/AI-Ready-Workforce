from __future__ import annotations

import subprocess
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path


INLINE_COWORK_QA_MANIFEST_SCHEMA = "aiw.candidate_workspace_inline_qa.v1"


COWORK_BRIEF_QA_MANIFEST_SCHEMA = "aiw.candidate_workspace_brief_qa.v1"


CANDIDATE_WORKSPACE_RUNTIME = "candidate_workspace"


ROOT_DIR = Path(__file__).resolve().parents[4]


REMOVED_INLINE_WORKSPACE_COPY = (
    "In progress",
    "AI Assistant active",
    "AI-assisted",
    "Applied after your approval",
)


INLINE_COWORK_REQUIRED_EVENTS = (
    "changeset_applied",
    "workspace_artifact_opened",
    "artifact_revision_saved",
    "artifact_revision_restored",
)


INLINE_COWORK_BROWSER_CHECKS = (
    "page_loaded",
    "files_activity_visible",
    "time_remaining_visible",
    "removed_workspace_copy_hidden",
    "single_composer_only",
    "eligible_outputs_only_selectable",
    "selection_replacement_atomic",
    "incomplete_submit_blocked",
    "incomplete_submit_opens_link_dialog",
    "agent_authored_change_applied",
    "applied_progress_summary",
    "mid_progress_partial_selection",
    "selection_reload_persistence",
    "selected_confirmation_mappings",
    "submission_cancelled_without_submit",
    "no_session_submitted_events",
    "session_remains_nonterminal",
    "visible_provenance_hidden",
    "ask_flow",
    "assistant_reply_integrity",
    "assistant_failure_retry_action",
    "assistant_failure_retry_integrity",
    "assistant_failure_retry_no_implicit_mutation",
    "request_review_in_conversation",
    "conversation_follow_up",
    "applied_receipt",
    "reload_persistence",
    "output_preview",
    "preview_first",
    "source_save",
    "keyboard_save",
    "cancel_restores_saved",
    "conflict_preserves_draft",
    "history_attribution",
    "source_preview",
    "source_read_only",
    "conversation_visible_with_file",
    "conversation_scroll_preserved",
    "message_chip_open",
    "keyboard_open_close_round_trip",
    "markdown_file_viewer",
    "csv_file_viewer",
    "text_file_viewer",
    "html_sandboxed_preview",
    "divider_resized",
    "active_file_divider_resized",
    "dirty_file_switch_guard",
    "close_reopen_round_trip",
    "close_focus_restore",
    "escape_focus_restore",
    "restore_preserves_history",
)


INLINE_COWORK_REQUIRED_SCREENSHOTS = (
    "02-partial-deliverable-selection.png",
)


def _git_sha() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            check=True,
            cwd=ROOT_DIR,
            text=True,
            timeout=5,
        )
    except Exception:
        return "unknown"
    return result.stdout.strip() or "unknown"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _candidate_start_url(*, app_base_url: str, session_id: str, tenant_id: str, candidate_id: str) -> str:
    params = urllib.parse.urlencode({"candidate_id": candidate_id, "organization_id": tenant_id})
    return f"{app_base_url.rstrip('/')}/session/{session_id}/start?{params}"
