from __future__ import annotations

import json
import time
from typing import Any

from app.services.candidate_workspace import workspace_service
from app.sim.browser import BrowserSession
from scripts.candidate_workspace_qa.browser_controls import (
    _click_exact,
    _enabled_control_exact,
    _fill_exact,
    _single_composer_only,
    _wait_for_control,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.polling import (
    _wait_for_applied_changeset,
)


def _request_change_in_browser(
    browser: BrowserSession,
    *,
    session_id: str,
    instruction: str,
    excluded_ids: set[str],
) -> tuple[Any, dict[str, Any]]:
    snapshot = _wait_for_control(
        browser,
        name="Ask the AI Assistant",
        role="textbox",
        step="agent_proposal_composer",
    )
    if not _single_composer_only(snapshot):
        raise RuntimeError(
            "agent proposal flow requires one Ask the AI Assistant composer "
            "and no candidate-selected mode controls"
        )
    _fill_exact(
        browser,
        snapshot,
        name="Ask the AI Assistant",
        text=instruction,
        step="agent_proposal_fill",
    )
    browser.act(["press", "Enter"])
    changeset = _wait_for_applied_changeset(
        session_id,
        excluded_ids=excluded_ids,
    )
    proposal_snapshot = _wait_for_snapshot(
        browser,
        [str(changeset["summary"]), instruction],
        step="inline_changeset_proposal",
        timeout_seconds=30.0,
    )
    return proposal_snapshot, changeset


def _expand_source_folders(
    browser: BrowserSession,
    *,
    path: str,
) -> Any:
    snapshot = browser.snapshot()
    for folder_name in [part for part in path.split("/")[:-1] if part]:
        snapshot = _wait_for_control(
            browser,
            name=f"{folder_name} folder",
            role="button",
            step=f"source_folder_{folder_name}",
        )
        control = _enabled_control_exact(
            snapshot,
            name=f"{folder_name} folder",
            role="button",
            step=f"source_folder_{folder_name}",
        )
        if not getattr(control, "states", {}).get("expanded"):
            snapshot = _click_exact(
                browser,
                snapshot,
                name=f"{folder_name} folder",
                step=f"source_folder_{folder_name}",
            )
    return snapshot


def _inline_decisions_absent(browser: BrowserSession) -> bool:
    expression = """() => {
      const labels = ["Apply", "Discard"];
      const names = (root) => Array.from(root?.querySelectorAll("button") || [])
        .filter((button) => button.offsetParent !== null)
        .map((button) => (button.getAttribute("aria-label") || button.textContent || "").trim());
      const mainNames = names(document.querySelector("main"));
      const railNames = names(document.querySelector("aside"));
      return `INLINE_DECISIONS=${labels.every((label) => !mainNames.includes(label))
        && labels.every((label) => !railNames.includes(label))
        && !mainNames.includes("Chat")}`;
    }"""
    result = browser._run(["eval", expression])
    return "INLINE_DECISIONS=true" in result.stdout


def _single_retry_action_in_main(browser: BrowserSession) -> bool:
    expression = """() => {
      const visibleButtons = (root) => Array.from(root?.querySelectorAll("button") || [])
        .filter((button) => button.offsetParent !== null)
        .filter((button) => (
          button.getAttribute("aria-label") || button.textContent || ""
        ).trim() === "Retry");
      const mainButtons = visibleButtons(document.querySelector("main"));
      const railButtons = visibleButtons(document.querySelector("aside"));
      return `INLINE_RETRY_ACTION=${mainButtons.length === 1
        && railButtons.length === 0}`;
    }"""
    result = browser._run(["eval", expression])
    return "INLINE_RETRY_ACTION=true" in result.stdout


def _retry_action_absent(browser: BrowserSession) -> bool:
    expression = """() => {
      const visibleRetryButtons = Array.from(document.querySelectorAll("button"))
        .filter((button) => button.offsetParent !== null)
        .filter((button) => (
          button.getAttribute("aria-label") || button.textContent || ""
        ).trim() === "Retry");
      return `RETRY_ACTION_ABSENT=${visibleRetryButtons.length === 0}`;
    }"""
    result = browser._run(["eval", expression])
    return "RETRY_ACTION_ABSENT=true" in result.stdout


def _completed_progress_rows_match(
    browser: BrowserSession,
    expected_labels: list[str],
) -> bool:
    expected_json = json.dumps(expected_labels)
    expression = f"""() => {{
      const expected = {expected_json};
      const progress = document.querySelector('[role=progressbar]');
      const section = progress?.closest('section');
      const completed = Array.from(section?.querySelectorAll('.line-through') || [])
        .map((element) => (element.textContent || '').trim())
        .filter(Boolean);
      return `COMPLETED_PROGRESS_ROWS=${{expected.length > 0
        && completed.length === expected.length
        && expected.every((label) => completed.includes(label))}}`;
    }}"""
    result = browser._run(["eval", expression])
    return "COMPLETED_PROGRESS_ROWS=true" in result.stdout


def _wait_for_completed_progress(
    browser: BrowserSession,
    *,
    session_id: str,
    expected_label: str,
    timeout_seconds: float = 20.0,
) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        steps = workspace_service.session_progress(session_id)
        backend_matches = (
            len(steps) == 1
            and steps[0].get("label") == expected_label
            and steps[0].get("state") == "done"
        )
        if backend_matches and _completed_progress_rows_match(
            browser,
            [expected_label],
        ):
            return True
        time.sleep(0.5)
    return False


def _open_deliverable_dialog(browser: BrowserSession, *, label: str, linked: bool) -> Any:
    name = f"Change the artifact for {label}" if linked else f"Link an artifact to {label}"
    snapshot = _wait_for_control(browser, name=name, role="button", step="link_slot")
    _click_exact(browser, snapshot, name=name, step="link_slot")
    return _wait_for_snapshot(
        browser, [f"Select the artifact to submit as your {label}"], step="link_dialog"
    )


def _link_deliverable(
    browser: BrowserSession, *, label: str, filename: str, linked: bool,
) -> None:
    _open_deliverable_dialog(browser, label=label, linked=linked)
    choice = _wait_for_control(browser, name=filename, role="radio", step="link_choice")
    _click_exact(browser, choice, name=filename, role="radio", step="link_choice")
    confirm = _wait_for_control(browser, name="Link", role="button", step="link_confirm")
    _click_exact(browser, confirm, name="Link", step="link_confirm")


def _selection_controls_are_scoped(
    snapshot: Any, *, expected_names: list[str], forbidden_artifact_titles: list[str],
) -> bool:
    names = {control.name for control in snapshot.controls if control.role == "radio"}
    return names == set(expected_names) and not names.intersection(forbidden_artifact_titles)


def _wait_for_selection_state(
    browser: BrowserSession, *, selected: dict[str, str | None], timeout_seconds: float = 20.0,
) -> bool:
    expected_json = json.dumps(selected)
    expression = f"""() => {{
      const expected = {expected_json};
      return `DELIVERABLE_SELECTION_STATE=${{Object.entries(expected).every(([key, file]) => {{
        const slot = document.getElementById(`cowork-deliverable-${{key}}`);
        if (!slot) return false;
        return file ? slot.textContent.includes(file)
          : (slot.getAttribute('aria-label') || '').startsWith('Link an artifact to ');
      }})}}`;
    }}"""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if "DELIVERABLE_SELECTION_STATE=true" in browser._run(["eval", expression]).stdout:
            return True
        time.sleep(0.5)
    return False


def _submit_dialog_visible(browser: BrowserSession) -> bool:
    expression = (
        "() => `SUBMIT_DIALOG=${Boolean("
        "document.querySelector('[role=alertdialog]'))}`"
    )
    result = browser._run(["eval", expression])
    return "SUBMIT_DIALOG=true" in result.stdout
