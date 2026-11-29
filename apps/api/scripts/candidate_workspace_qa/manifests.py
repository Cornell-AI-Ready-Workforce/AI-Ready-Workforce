from __future__ import annotations

from pathlib import Path
from typing import Any
from scripts.candidate_workspace_qa.common import (
    COWORK_BRIEF_QA_MANIFEST_SCHEMA,
    INLINE_COWORK_BROWSER_CHECKS,
    INLINE_COWORK_QA_MANIFEST_SCHEMA,
    INLINE_COWORK_REQUIRED_EVENTS,
    INLINE_COWORK_REQUIRED_SCREENSHOTS,
    _git_sha,
    _now_iso,
)


def _build_inline_cowork_manifest(
    *,
    api_base_url: str,
    app_base_url: str,
    session_id: str,
    candidate_start_url: str,
    artifact_ids: list[str],
    changeset_ids: list[str],
    event_counts: dict[str, int],
    screenshots: list[Path],
    browser_checks: dict[str, bool],
) -> dict[str, Any]:
    screenshot_paths = [Path(path) for path in screenshots]
    screenshot_names = {path.name for path in screenshot_paths}
    browser_check_contract_matches = set(browser_checks) == set(
        INLINE_COWORK_BROWSER_CHECKS
    )
    status = (
        "passed"
        if browser_check_contract_matches
        and all(browser_checks.get(check) is True for check in INLINE_COWORK_BROWSER_CHECKS)
        and all(
            event_counts.get(event_type, 0) >= 1
            for event_type in INLINE_COWORK_REQUIRED_EVENTS
        )
        and all(
            required_name in screenshot_names
            for required_name in INLINE_COWORK_REQUIRED_SCREENSHOTS
        )
        and all(path.is_file() and path.stat().st_size > 0 for path in screenshot_paths)
        else "failed"
    )
    return {
        "schema": INLINE_COWORK_QA_MANIFEST_SCHEMA,
        "status": status,
        "generated_at": _now_iso(),
        "git_sha": _git_sha(),
        "api_base_url": api_base_url.rstrip("/"),
        "app_base_url": app_base_url.rstrip("/"),
        "session_id": session_id,
        "candidate_start_url": candidate_start_url,
        "artifacts": artifact_ids,
        "changesets": changeset_ids,
        "event_counts": event_counts,
        "browser_checks": browser_checks,
        "screenshots": [str(path) for path in screenshots],
    }


def _build_cowork_brief_manifest(
    *,
    api_base_url: str,
    app_base_url: str,
    brief_session_id: str,
    blocked_session_id: str,
    brief: dict[str, Any],
    checks: dict[str, bool],
    screenshots: list[Path],
) -> dict[str, Any]:
    status = "passed" if all(checks.values()) else "failed"
    return {
        "schema": COWORK_BRIEF_QA_MANIFEST_SCHEMA,
        "status": status,
        "generated_at": _now_iso(),
        "git_sha": _git_sha(),
        "api_base_url": api_base_url.rstrip("/"),
        "app_base_url": app_base_url.rstrip("/"),
        "brief_session_id": brief_session_id,
        "blocked_session_id": blocked_session_id,
        "brief": brief,
        "checks": checks,
        "screenshots": [str(path) for path in screenshots],
    }
