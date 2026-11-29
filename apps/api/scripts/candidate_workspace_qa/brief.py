from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from app.core.principal_context import PrincipalContext, with_principal
from app.services.org_directory import ensure_organization
from app.sim.browser import BrowserSession
from scripts.candidate_workspace_qa.browser_controls import (
    _snapshot_has_composer,
    _wait_for_snapshot,
)
from scripts.candidate_workspace_qa.common import (
    ROOT_DIR,
    _candidate_start_url,
)
from scripts.candidate_workspace_qa.fixtures import (
    _brief_deliverable_labels,
    _cowork_brief_snapshot,
    _seed_cowork_session,
)
from scripts.candidate_workspace_qa.manifests import (
    _build_cowork_brief_manifest,
)


def _workspace_unavailable_script() -> str:
    """JS that fault-injects backend unavailability for the workspace GETs only.

    Patches ``window.fetch`` to reject client-side workspace requests, leaving the
    server-side session load (a Server Action, not ``window.fetch``) untouched — so
    the session loads and the workspace shell renders, then the workspace polls
    fail and the surface blocks. This is the least invasive fault the browser
    harness supports (an ``eval``), scoped to ``workspace/`` request URLs.
    """
    return (
        "() => { const orig = window.fetch;"
        " window.fetch = (input, init) => {"
        " const url = typeof input === 'string' ? input : (input && input.url) || '';"
        " if (url.indexOf('workspace/') !== -1) {"
        " return Promise.reject(new TypeError('workspace backend unavailable (QA fault injection)'));"
        " } return orig(input, init); };"
        " return 'COWORK_FAULT_INSTALLED'; }"
    )


def _workspace_block_expression() -> str:
    """JS returning a sentinel that reports whether the full-surface workspace
    block is rendered — keyed on the ``cowork-workspace-blocked`` testid, so it is
    distinct from the right rail's transient action-error alert (rule 1c)."""
    return (
        "() => 'COWORK_BLOCK=' + Boolean("
        "document.querySelector('[data-testid=cowork-workspace-blocked]'))"
    )


def _stdout_reports_block(stdout: str) -> bool:
    return "COWORK_BLOCK=true" in stdout


def _workspace_blocked(browser: BrowserSession) -> bool:
    result = browser._run(["eval", _workspace_block_expression()])
    return _stdout_reports_block(result.stdout)


def _evaluate_cowork_brief_checks(
    *,
    brief_screen: str,
    brief: dict[str, Any],
    workspace_blocked: bool,
    composer_present: bool,
) -> dict[str, bool]:
    labels = _brief_deliverable_labels(brief)
    return {
        "brief_title_rendered": str(brief["title"]) in brief_screen,
        "brief_deliverables_rendered": all(label in brief_screen for label in labels),
        # Simulated backend unavailability must block the WHOLE surface: the
        # CoworkWorkspaceBlocked marker is present (distinct from the right rail's
        # transient alert) and the composer is gone. Copy is not asserted.
        "backend_unavailable_blocks": workspace_blocked and not composer_present,
    }


def _wait_for_workspace_block(browser: BrowserSession, *, step: str, timeout_seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if _workspace_blocked(browser):
            return True
        time.sleep(0.5)
    raise RuntimeError(f"{step} did not reach the workspace-blocked state")


def run_cowork_brief_qa(args: argparse.Namespace) -> dict[str, Any]:
    api_base_url = args.api_base_url.rstrip("/")
    app_base_url = args.app_base_url.rstrip("/")
    principal = PrincipalContext(
        tenant_id=args.tenant_id,
        user_id="candidate_workspace_live_qa",
        actor_type="dev_bootstrap",
        roles=("admin",),
    )
    with with_principal(principal):
        ensure_organization(args.tenant_id)
        brief = _cowork_brief_snapshot()
        render_session_id = _seed_cowork_session(
            tenant_id=args.tenant_id, candidate_id=args.candidate_id, brief=brief
        )
        fault_session_id = _seed_cowork_session(
            tenant_id=args.tenant_id, candidate_id=args.candidate_id, brief=brief
        )
        screenshot_dir = Path(args.screenshot_dir)
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        screenshots: list[Path] = []

        browser = BrowserSession(
            args.browser_session,
            cwd=ROOT_DIR,
            headed=args.headed,
            browser=args.browser,
            viewport=(1440, 960),
        )
        try:
            # Scenario 1 — the frozen brief renders on the real route.
            render_url = _candidate_start_url(
                app_base_url=app_base_url,
                session_id=render_session_id,
                tenant_id=args.tenant_id,
                candidate_id=args.candidate_id,
            )
            browser.goto(render_url)
            brief_snapshot = _wait_for_snapshot(
                browser,
                [brief["title"], *_brief_deliverable_labels(brief)],
                step="cowork_brief_render",
                timeout_seconds=20.0,
            )
            brief_shot = screenshot_dir / "01-cowork-brief.png"
            if browser.screenshot(brief_shot):
                screenshots.append(brief_shot)

            # Scenario 2 — simulated backend unavailability. Let the workspace load,
            # then fault-inject window.fetch so the workspace polls fail, and assert
            # the full-surface block (marker present, composer gone).
            fault_url = _candidate_start_url(
                app_base_url=app_base_url,
                session_id=fault_session_id,
                tenant_id=args.tenant_id,
                candidate_id=args.candidate_id,
            )
            browser.goto(fault_url)
            _wait_for_snapshot(browser, [brief["title"]], step="cowork_fault_preblock", timeout_seconds=20.0)
            browser.act(["eval", _workspace_unavailable_script()])
            workspace_blocked = _wait_for_workspace_block(
                browser, step="cowork_backend_unavailable_block"
            )
            blocked_snapshot = browser.snapshot()
            composer_present = _snapshot_has_composer(blocked_snapshot)
            blocked_shot = screenshot_dir / "02-cowork-backend-unavailable-block.png"
            if browser.screenshot(blocked_shot):
                screenshots.append(blocked_shot)
        finally:
            browser.close()

        checks = _evaluate_cowork_brief_checks(
            brief_screen=str(getattr(brief_snapshot, "screen", "")),
            brief=brief,
            workspace_blocked=workspace_blocked,
            composer_present=composer_present,
        )
        return _build_cowork_brief_manifest(
            api_base_url=api_base_url,
            app_base_url=app_base_url,
            brief_session_id=render_session_id,
            blocked_session_id=fault_session_id,
            brief=brief,
            checks=checks,
            screenshots=screenshots,
        )
