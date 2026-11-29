from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
import inspect
from scripts.candidate_workspace_qa import (
    browser_controls,
    browser_flows,
    common,
    fixtures,
    integrity,
    manifests,
)
from scripts.candidate_workspace_qa.brief import _evaluate_cowork_brief_checks

ROOT = Path(__file__).resolve().parents[3]


def test_inline_cowork_manifest_requires_every_check_and_nonterminal_evidence(
    tmp_path: Path,
):
    browser_checks = {
        check: True for check in common.INLINE_COWORK_BROWSER_CHECKS
    }
    partial_selection = tmp_path / "02-partial-deliverable-selection.png"
    partial_selection.write_bytes(b"png")
    event_counts = {
        "changeset_applied": 1,
        "artifact_revision_restored": 1,
        "workspace_artifact_opened": 1,
        "artifact_revision_saved": 1,
    }

    assert {
        "preview_first",
        "source_save",
        "keyboard_save",
        "cancel_restores_saved",
        "conflict_preserves_draft",
        "history_attribution",
        "source_read_only",
        "html_sandboxed_preview",
        "active_file_divider_resized",
        "dirty_file_switch_guard",
        "close_reopen_round_trip",
        "restore_preserves_history",
    }.issubset(common.INLINE_COWORK_BROWSER_CHECKS)

    manifest = manifests._build_inline_cowork_manifest(
        api_base_url="http://127.0.0.1:8881",
        app_base_url="http://127.0.0.1:3024",
        session_id="session-inline",
        candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
        artifact_ids=["source-1", "output-1"],
        changeset_ids=["chat-then-allow", "deny", "stale"],
        event_counts=event_counts,
        screenshots=[partial_selection],
        browser_checks=browser_checks,
    )

    assert manifest["schema"] == "aiw.candidate_workspace_inline_qa.v1"
    assert manifest["status"] == "passed"
    assert manifest["artifacts"] == ["source-1", "output-1"]
    assert manifest["changesets"] == ["chat-then-allow", "deny", "stale"]

    missing_failure_receipt = manifests._build_inline_cowork_manifest(
        api_base_url="http://127.0.0.1:8881",
        app_base_url="http://127.0.0.1:3024",
        session_id="session-inline",
        candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
        artifact_ids=[],
        changeset_ids=[],
        event_counts={**event_counts, "artifact_revision_restored": 0},
        screenshots=[],
        browser_checks=browser_checks,
    )
    assert missing_failure_receipt["status"] == "failed"

    missing_browser_check = manifests._build_inline_cowork_manifest(
        api_base_url="http://127.0.0.1:8881",
        app_base_url="http://127.0.0.1:3024",
        session_id="session-inline",
        candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
        artifact_ids=[],
        changeset_ids=[],
        event_counts=event_counts,
        screenshots=[],
        browser_checks={**browser_checks, "source_preview": False},
    )
    assert missing_browser_check["status"] == "failed"

    for required_check in common.INLINE_COWORK_BROWSER_CHECKS:
        missing_required_check = manifests._build_inline_cowork_manifest(
            api_base_url="http://127.0.0.1:8881",
            app_base_url="http://127.0.0.1:3024",
            session_id="session-inline",
            candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
            artifact_ids=[],
            changeset_ids=[],
            event_counts=event_counts,
            screenshots=[],
            browser_checks={
                key: value
                for key, value in browser_checks.items()
                if key != required_check
            },
        )
        assert missing_required_check["status"] == "failed"

    missing_partial_screenshot = manifests._build_inline_cowork_manifest(
        api_base_url="http://127.0.0.1:8881",
        app_base_url="http://127.0.0.1:3024",
        session_id="session-inline",
        candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
        artifact_ids=[],
        changeset_ids=[],
        event_counts=event_counts,
        screenshots=[tmp_path / "inline.png"],
        browser_checks=browser_checks,
    )
    assert missing_partial_screenshot["status"] == "failed"

    empty_partial_selection = tmp_path / "empty" / partial_selection.name
    empty_partial_selection.parent.mkdir()
    empty_partial_selection.touch()
    empty_screenshot_manifest = manifests._build_inline_cowork_manifest(
        api_base_url="http://127.0.0.1:8881",
        app_base_url="http://127.0.0.1:3024",
        session_id="session-inline",
        candidate_start_url="http://127.0.0.1:3024/session/session-inline/start",
        artifact_ids=[],
        changeset_ids=[],
        event_counts=event_counts,
        screenshots=[empty_partial_selection],
        browser_checks=browser_checks,
    )
    assert empty_screenshot_manifest["status"] == "failed"


def test_assistant_reply_integrity_requires_distinct_linked_contextual_replies():
    first_request = {
        "message_id": "candidate-ask",
        "role": "candidate",
        "body": "What evidence should I check before editing the kickoff email?",
        "metadata": {},
    }
    first_reply = {
        "message_id": "assistant-ask",
        "role": "assistant",
        "body": "Before editing the kickoff email, check proposal_intake.md.",
        "metadata": {"request_message_id": "candidate-ask"},
    }
    follow_up_request = {
        "message_id": "candidate-follow-up",
        "role": "candidate",
        "body": "Before I approve, explain which evidence supports this proposed change.",
        "metadata": {},
    }
    follow_up_reply = {
        "message_id": "assistant-follow-up",
        "role": "assistant",
        "body": (
            "The saved change adds the evidence reminder. Compare it with "
            "proposal_intake.md."
        ),
        "metadata": {"request_message_id": "candidate-follow-up"},
    }
    events = [
        {
            "event_type": "assistant_turn_completed",
            "payload": {
                "request_message_id": "candidate-ask",
                "outcome_kind": "assistant_message",
                "assistant_message_id": "assistant-ask",
            },
        },
        {
            "event_type": "assistant_turn_completed",
            "payload": {
                "request_message_id": "candidate-follow-up",
                "outcome_kind": "assistant_message",
                "assistant_message_id": "assistant-follow-up",
            },
        },
    ]
    messages = [first_request, first_reply, follow_up_request, follow_up_reply]

    assert integrity._assistant_reply_integrity(
        messages=messages,
        events=events,
        first_request_body=first_request["body"],
        follow_up_request_body=follow_up_request["body"],
    ) is True
    assert integrity._assistant_reply_integrity(
        messages=[
            first_request,
            first_reply,
            follow_up_request,
            {**follow_up_reply, "body": first_reply["body"]},
        ],
        events=events,
        first_request_body=first_request["body"],
        follow_up_request_body=follow_up_request["body"],
    ) is False
    assert integrity._assistant_reply_integrity(
        messages=messages,
        events=events[:1],
        first_request_body=first_request["body"],
        follow_up_request_body=follow_up_request["body"],
    ) is False


def test_retryable_assistant_failure_fixture_persists_one_linked_request(client):
    from app.services.candidate_workspace import workspace_service
    from app.repositories.runtime import session_repository

    session_id = fixtures._seed_cowork_session(
        tenant_id="tenant_a",
        candidate_id="candidate_retry_live_qa",
        brief=fixtures._cowork_brief_snapshot(),
    )

    failure = fixtures._seed_retryable_assistant_failure(
        session_id=session_id,
        candidate_id="candidate_retry_live_qa",
    )

    messages = workspace_service.list_messages(session_id)
    events = session_repository.list_events(UUID(session_id))
    conversation = workspace_service.conversation_items(
        session_id,
        tenant_id="tenant_a",
    )
    items = conversation["items"]
    failure_items = [item for item in items if item["kind"] == "assistant_failure"]

    assert [message["message_id"] for message in messages] == [
        failure["request_message_id"]
    ]
    assert messages[0]["metadata"] == {"interaction_type": "ask"}
    assert [
        event["event_type"]
        for event in events
        if event["event_type"].startswith("assistant_turn_")
    ] == ["assistant_turn_started", "assistant_turn_failed"]
    assert failure_items == [
        {
            "kind": "assistant_failure",
            "stream_position": failure_items[0]["stream_position"],
            "occurred_at": failure_items[0]["occurred_at"],
            "request_message_id": failure["request_message_id"],
            "assistant_turn_id": failure["assistant_turn_id"],
            "error_code": "assistant_turn_provider_unavailable",
            "can_retry": True,
        }
    ]
    started_payload = next(
        event["payload"]
        for event in events
        if event["event_type"] == "assistant_turn_started"
    )
    assert started_payload["candidate_id"] == "candidate_retry_live_qa"


def test_assistant_retry_integrity_requires_one_claim_and_one_linked_reply():
    request_message_id = "candidate-request"
    failed_turn_id = "failed-turn"
    retry_turn_id = "retry-turn"
    candidate_id = "candidate_retry_live_qa"
    messages = [
        {
            "message_id": request_message_id,
            "role": "candidate",
            "body": "Check the visible evidence.",
            "metadata": {"interaction_type": "ask"},
        },
        {
            "message_id": "assistant-reply",
            "role": "assistant",
            "body": "Check intake_notes.md before editing.",
            "metadata": {
                "request_message_id": request_message_id,
                "assistant_turn_id": retry_turn_id,
            },
        },
    ]
    events = [
        {
            "event_type": "assistant_turn_retry_requested",
            "payload": {
                "actor_type": "candidate",
                "assistant_turn_id": retry_turn_id,
                "candidate_id": candidate_id,
                "request_message_id": request_message_id,
                "retry_of_assistant_turn_id": failed_turn_id,
            },
        },
        {
            "event_type": "assistant_turn_started",
            "payload": {
                "actor_type": "assistant",
                "assistant_turn_id": retry_turn_id,
                "candidate_id": candidate_id,
                "request_message_id": request_message_id,
            },
        },
        {
            "event_type": "assistant_turn_completed",
            "payload": {
                "actor_type": "assistant",
                "assistant_turn_id": retry_turn_id,
                "request_message_id": request_message_id,
                "outcome_kind": "assistant_message",
                "assistant_message_id": "assistant-reply",
            },
        },
    ]
    conversation_items = [
        {
            "kind": "assistant_failure",
            "request_message_id": request_message_id,
            "assistant_turn_id": failed_turn_id,
            "can_retry": False,
        }
    ]

    assert integrity._assistant_retry_integrity(
        messages=messages,
        events=events,
        conversation_items=conversation_items,
        request_message_id=request_message_id,
        failed_turn_id=failed_turn_id,
        candidate_id=candidate_id,
    ) is True
    assert integrity._assistant_retry_integrity(
        messages=[messages[0], messages[0], messages[1]],
        events=events,
        conversation_items=conversation_items,
        request_message_id=request_message_id,
        failed_turn_id=failed_turn_id,
        candidate_id=candidate_id,
    ) is False
    assert integrity._assistant_retry_integrity(
        messages=messages,
        events=events,
        conversation_items=[
            {**conversation_items[0], "can_retry": True},
        ],
        request_message_id=request_message_id,
        failed_turn_id=failed_turn_id,
        candidate_id=candidate_id,
    ) is False


def test_capture_fails_closed_when_the_browser_cannot_write_the_screenshot(
    tmp_path: Path,
):
    browser = SimpleNamespace(screenshot=lambda _path: False)

    with pytest.raises(RuntimeError, match="could not capture required screenshot"):
        browser_controls._capture(browser, tmp_path / "required.png", [])

    def write_empty(path: Path) -> bool:
        path.touch()
        return True

    with pytest.raises(RuntimeError, match="could not capture required screenshot"):
        browser_controls._capture(
            SimpleNamespace(screenshot=write_empty),
            tmp_path / "empty.png",
            [],
        )


def test_exact_control_selection_ignores_disabled_duplicate_and_rejects_ambiguity():
    toggle = SimpleNamespace(
        name="Send question",
        role="button",
        ref="toggle",
        disabled=False,
    )
    disabled_submit = SimpleNamespace(
        name="Send question",
        role="button",
        ref="submit",
        disabled=True,
    )
    snapshot = SimpleNamespace(controls=(toggle, disabled_submit))

    assert (
        browser_controls._enabled_control_exact(
            snapshot,
            name="Send question",
            role="button",
            step="question_submit",
        )
        is toggle
    )

    ambiguous = SimpleNamespace(
        controls=(
            toggle,
            SimpleNamespace(
                name="Send question",
                role="button",
                ref="submit",
                disabled=False,
            ),
        )
    )
    with pytest.raises(RuntimeError, match="question_submit expected one enabled"):
        browser_controls._enabled_control_exact(
            ambiguous,
            name="Send question",
            role="button",
            step="question_submit",
        )


def test_single_composer_guard_rejects_every_legacy_mode_control():
    composer = SimpleNamespace(
        name="Ask the AI Assistant",
        role="textbox",
        ref="composer",
        disabled=False,
    )
    send = SimpleNamespace(
        name="Send question",
        role="button",
        ref="send",
        disabled=False,
    )

    assert browser_controls._single_composer_only(
        SimpleNamespace(controls=(composer, send))
    ) is True

    for legacy in (
        SimpleNamespace(
            name="Request change",
            role="button",
            ref="mode",
            disabled=False,
        ),
        SimpleNamespace(
            name="Request a change",
            role="textbox",
            ref="request",
            disabled=False,
        ),
        SimpleNamespace(
            name="Composer mode",
            role="group",
            ref="group",
            disabled=False,
        ),
    ):
        assert browser_controls._single_composer_only(
            SimpleNamespace(controls=(composer, send, legacy))
        ) is False


def test_agent_proposal_request_uses_only_the_single_chat_composer(monkeypatch):
    composer = SimpleNamespace(
        name="Ask the AI Assistant",
        role="textbox",
        ref="composer",
        disabled=False,
    )
    snapshot = SimpleNamespace(controls=(composer,), screen="Workspace")
    proposal_snapshot = SimpleNamespace(
        controls=(),
        screen="Updated · 1 file",
    )

    class FakeBrowser:
        def __init__(self):
            self.actions: list[list[str]] = []

        def snapshot(self):
            return snapshot

        def act(self, args: list[str]):
            self.actions.append(args)
            return "", snapshot

    browser = FakeBrowser()
    waited_names: list[str] = []
    filled: list[tuple[str, str]] = []

    def wait_for_control(_browser, *, name, role, step, timeout_seconds=20.0):
        del role, step, timeout_seconds
        waited_names.append(name)
        return snapshot

    def fill_exact(_browser, _snapshot, *, name, text, step):
        del step
        filled.append((name, text))
        return snapshot

    monkeypatch.setattr(browser_flows, "_wait_for_control", wait_for_control)
    monkeypatch.setattr(browser_flows, "_fill_exact", fill_exact)
    monkeypatch.setattr(
        browser_flows,
        "_click_exact",
        lambda *_args, **_kwargs: pytest.fail("single-composer flow must not toggle a mode"),
    )
    monkeypatch.setattr(
        browser_flows,
        "_wait_for_applied_changeset",
        lambda *_args, **_kwargs: {"changeset_id": "cs-agent", "summary": "Update email"},
    )
    monkeypatch.setattr(
        browser_flows,
        "_wait_for_snapshot",
        lambda *_args, **_kwargs: proposal_snapshot,
    )

    result_snapshot, changeset = browser_flows._request_change_in_browser(
        browser,
        session_id="session-1",
        instruction="Improve the kickoff email and show me the proposed edit.",
        excluded_ids=set(),
    )

    assert result_snapshot is proposal_snapshot
    assert changeset == {"changeset_id": "cs-agent", "summary": "Update email"}
    assert waited_names == ["Ask the AI Assistant"]
    assert filled == [
        (
            "Ask the AI Assistant",
            "Improve the kickoff email and show me the proposed edit.",
        )
    ]
    assert browser.actions == [["press", "Enter"]]


def test_cowork_brief_qa_seeder_persists_frozen_instrument(client):
    from app.services.instrument_snapshot import require_instrument_snapshot
    from app.repositories.runtime import session_repository

    session_id = fixtures._seed_cowork_session(
        tenant_id="tenant_a",
        candidate_id="candidate_cowork_brief_qa",
        brief=fixtures._cowork_brief_snapshot(),
    )

    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    assert session.simulation_spec_id == instrument["simulation_spec"]["id"]
    assert not hasattr(session, "simulation_spec_hash")


def test_inline_cowork_seeder_freezes_renderable_files_and_ai_policy(client):
    from app.services.candidate_workspace import workspace_service
    from app.services.cowork_brief import compute_cowork_brief_from_snapshot
    from app.services.instrument_snapshot import require_instrument_snapshot
    from app.repositories.runtime import session_repository
    from app.services.source_pack_workspace import frozen_instrument_workspace_seed_plan

    session_id = fixtures._seed_cowork_session(
        tenant_id="tenant_a",
        candidate_id="candidate_inline_qa",
        brief=fixtures._cowork_brief_snapshot(),
    )
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    brief = compute_cowork_brief_from_snapshot(instrument)
    seed_plan = frozen_instrument_workspace_seed_plan(
        instrument,
        tenant_id="tenant_a",
    )
    artifacts = workspace_service.list_artifacts(session_id)
    event_types = {
        event["event_type"]
        for event in session_repository.list_events(UUID(session_id))
    }

    assert session.policy["workspace_runtime"] == "candidate_workspace"
    assert session.policy["assistant_mode"] == "assessment_ai_assisted"
    assert session.policy["time_limit_minutes"] == 30
    assert instrument["simulation_spec"]["assistant_policy"]["mode"] == "assessment_ai_assisted"
    assert "session_started" in event_types
    assert fixtures._brief_deliverable_labels(brief)
    assert any(material.metadata.get("ai_draft") is True for material in seed_plan.materials)
    assert any(material.metadata.get("ai_draft") is not True for material in seed_plan.materials)
    assert any(artifact["status"] == "source" for artifact in artifacts)
    assert any(artifact["status"] == "active" for artifact in artifacts)


def test_inline_selection_fixture_seeds_revised_alternatives_and_nonselectable_evidence(
    client,
):
    from app.services.cowork_brief import cowork_deliverable_progress
    from app.services.instrument_snapshot import require_instrument_snapshot
    from app.repositories.runtime import session_repository

    brief = fixtures._cowork_brief_snapshot()
    session_id = fixtures._seed_cowork_session(
        tenant_id="tenant_a",
        candidate_id="candidate_inline_selection_qa",
        brief=brief,
    )
    fixture = fixtures._prepare_selection_artifacts(session_id)
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    assert session.policy["direct_edit_capability_version"] == "1.0"
    progress = cowork_deliverable_progress(
        require_instrument_snapshot(session.instrument_snapshot),
        session_id=session_id,
        tenant_id="tenant_a",
    )

    assert set(fixture["slots"]) == {"proposal_summary", "kickoff_email"}
    assert len(fixture["slots"]["proposal_summary"]) == 2
    assert len(fixture["slots"]["kickoff_email"]) == 1
    assert [
        artifact["title"] for artifact in fixture["slots"]["proposal_summary"]
    ] == ["proposal_summary.json", "proposal_summary_alternative.json"]
    assert fixture["slots"]["kickoff_email"][0]["title"] == "kickoff_email.md"
    assert [row["selected_artifact_id"] for row in progress] == [
        fixture["slots"]["proposal_summary"][0]["artifact_id"],
        fixture["slots"]["kickoff_email"][0]["artifact_id"],
    ]
    assert len(progress[0]["eligible_artifact_ids"]) == 2
    assert fixture["generated_evidence"]["status"] == "generated_evidence"
    assert fixture["generated_evidence"]["artifact_id"] not in {
        artifact_id
        for row in progress
        for artifact_id in row["eligible_artifact_ids"]
    }
    assert {
        key: artifact["title"]
        for key, artifact in fixture["viewer_artifacts"].items()
    } == {
        "markdown": "viewer_guide.md",
        "csv": "viewer_data.csv",
        "text": "viewer_notes.txt",
        "html": "viewer_report.html",
    }
    assert all(
        artifact["status"] == "source"
        for artifact in fixture["viewer_artifacts"].values()
    )


def test_evaluate_cowork_brief_checks_pass_and_fail():
    brief = fixtures._cowork_brief_snapshot()
    labels = fixtures._brief_deliverable_labels(brief)
    brief_screen = "\n".join([brief["title"], *labels])

    passing = _evaluate_cowork_brief_checks(
        brief_screen=brief_screen, brief=brief, workspace_blocked=True, composer_present=False
    )
    assert passing == {
        "brief_title_rendered": True,
        "brief_deliverables_rendered": True,
        "backend_unavailable_blocks": True,
    }

    # Composer still present behind the block → the surface did not fully block.
    failing = _evaluate_cowork_brief_checks(
        brief_screen=brief_screen, brief=brief, workspace_blocked=True, composer_present=True
    )
    assert failing["backend_unavailable_blocks"] is False

    # Block marker absent (e.g. a generic session/auth error, not the workspace
    # block) → the backend-unavailable check must fail.
    not_workspace = _evaluate_cowork_brief_checks(
        brief_screen=brief_screen, brief=brief, workspace_blocked=False, composer_present=False
    )
    assert not_workspace["backend_unavailable_blocks"] is False


def test_inline_live_qa_never_runs_terminal_submit_and_captures_review_states():
    script = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "apps/api/scripts/candidate_workspace_qa").glob("*.py")
    )

    assert "sacrificial_submit_terminal" not in script
    assert "_selected_submission_evidence" not in script
    assert '"02-partial-deliverable-selection.png"' in script
    assert '"03-selected-deliverables-confirmation.png"' in script
    assert 'browser_checks["no_session_submitted_events"]' in script
    assert 'browser_checks["assistant_failure_retry_action"]' in script
    assert 'browser_checks["assistant_failure_retry_integrity"]' in script
    assert 'browser_checks["assistant_failure_retry_no_implicit_mutation"]' in script

    proposal_helper = inspect.getsource(browser_flows._request_change_in_browser)
    assert 'name="Ask the AI Assistant"' in proposal_helper
    assert 'name="Request change"' not in proposal_helper
    assert 'name="Request a change"' not in proposal_helper

    inline_run = (
        ROOT / "apps/api/scripts/candidate_workspace_qa/assistant_flow.py"
    ).read_text(encoding="utf-8")
    mid_progress_capture = inline_run.index(
        'screenshot_dir / "02-partial-deliverable-selection.png"'
    )
    assert inline_run.index('step="ask_response"') < inline_run.index(
        'step="assistant_failure_retry"'
    ) < inline_run.index(
        'step="changeset_follow_up_response"'
    ) < inline_run.index('step="changeset_applied_receipt"') < mid_progress_capture
    assert (
        '"Compare the saved change with intake_notes.md."'
        in inline_run
    )
