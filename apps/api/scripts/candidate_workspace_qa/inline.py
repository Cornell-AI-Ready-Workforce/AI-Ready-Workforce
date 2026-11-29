from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from app.core.principal_context import PrincipalContext, with_principal
from app.services.candidate_workspace import workspace_service
from app.services.org_directory import ensure_organization
from app.repositories.runtime import (
    session_repository,
)
from app.sim.browser import BrowserSession
from scripts.candidate_workspace_qa.assistant_flow import (
    _check_assistant_flow,
)
from scripts.candidate_workspace_qa.common import (
    INLINE_COWORK_BROWSER_CHECKS,
    ROOT_DIR,
    _candidate_start_url,
)
from scripts.candidate_workspace_qa.editing_flow import (
    _check_output_editing,
)
from scripts.candidate_workspace_qa.fixtures import (
    _cowork_brief_snapshot,
    _prepare_selection_artifacts,
    _seed_cowork_session,
)
from scripts.candidate_workspace_qa.manifests import (
    _build_inline_cowork_manifest,
)
from scripts.candidate_workspace_qa.polling import (
    _event_counts,
)
from scripts.candidate_workspace_qa.selection_flow import (
    _check_initial_selection,
    _check_selected_submission,
)
from scripts.candidate_workspace_qa.viewer_flow import (
    _check_file_viewers,
)


def run_inline_cowork_qa(args: argparse.Namespace) -> dict[str, Any]:
    api_base_url = args.api_base_url.rstrip("/")
    app_base_url = args.app_base_url.rstrip("/")
    principal = PrincipalContext(
        tenant_id=args.tenant_id,
        user_id="candidate_workspace_inline_live_qa",
        actor_type="dev_bootstrap",
        roles=("admin",),
    )
    with with_principal(principal):
        ensure_organization(args.tenant_id)
        return _run_inline_cowork_qa_with_principal(
            args,
            api_base_url=api_base_url,
            app_base_url=app_base_url,
        )


def _run_inline_cowork_qa_with_principal(
    args: argparse.Namespace,
    *,
    api_base_url: str,
    app_base_url: str,
) -> dict[str, Any]:
    brief = _cowork_brief_snapshot()
    session_id = _seed_cowork_session(
        tenant_id=args.tenant_id,
        candidate_id=args.candidate_id,
        brief=brief,
    )
    selection_fixture = _prepare_selection_artifacts(session_id)
    start_url = _candidate_start_url(
        app_base_url=app_base_url,
        session_id=session_id,
        tenant_id=args.tenant_id,
        candidate_id=args.candidate_id,
    )
    screenshot_dir = Path(args.screenshot_dir)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    screenshots: list[Path] = []
    changeset_ids: list[str] = []
    browser_checks = {
        check: False for check in INLINE_COWORK_BROWSER_CHECKS
    }

    browser = BrowserSession(
        args.browser_session,
        cwd=ROOT_DIR,
        headed=args.headed,
        browser=args.browser,
        viewport=(1440, 960),
    )
    try:
        source_artifact, proposal_alternative, kickoff_output, output_artifact = _check_initial_selection(
            args=args,
            browser=browser,
            browser_checks=browser_checks,
            screenshot_dir=screenshot_dir,
            screenshots=screenshots,
            selection_fixture=selection_fixture,
            session_id=session_id,
            start_url=start_url,
        )

        _check_assistant_flow(
            args=args,
            browser=browser,
            browser_checks=browser_checks,
            changeset_ids=changeset_ids,
            proposal_alternative=proposal_alternative,
            screenshot_dir=screenshot_dir,
            screenshots=screenshots,
            session_id=session_id,
        )

        _check_selected_submission(
            args=args,
            browser=browser,
            browser_checks=browser_checks,
            kickoff_output=kickoff_output,
            proposal_alternative=proposal_alternative,
            screenshot_dir=screenshot_dir,
            screenshots=screenshots,
            session_id=session_id,
        )

        output_open_name, keyboard_revision = _check_output_editing(
            args=args,
            browser=browser,
            browser_checks=browser_checks,
            output_artifact=output_artifact,
            proposal_alternative=proposal_alternative,
        )

        _check_file_viewers(
            browser=browser,
            browser_checks=browser_checks,
            keyboard_revision=keyboard_revision,
            kickoff_output=kickoff_output,
            output_artifact=output_artifact,
            output_open_name=output_open_name,
            screenshot_dir=screenshot_dir,
            screenshots=screenshots,
            selection_fixture=selection_fixture,
            session_id=session_id,
            source_artifact=source_artifact,
        )

        browser_checks["no_session_submitted_events"] = (
            _event_counts(session_id).get("session_submitted", 0) == 0
        )
        final_session = session_repository.get_session(session_id)
        browser_checks["session_remains_nonterminal"] = (
            final_session is not None
            and str(final_session.status).strip().lower() in {"active", "in_progress"}
        )
    finally:
        browser.close()

    return _build_inline_cowork_manifest(
        api_base_url=api_base_url,
        app_base_url=app_base_url,
        session_id=session_id,
        candidate_start_url=start_url,
        artifact_ids=[
            artifact["artifact_id"]
            for artifact in workspace_service.list_artifacts(session_id)
        ],
        changeset_ids=changeset_ids,
        event_counts=_event_counts(session_id),
        screenshots=screenshots,
        browser_checks=browser_checks,
    )
