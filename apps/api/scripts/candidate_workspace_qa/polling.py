from __future__ import annotations

import time
from collections import Counter
from typing import Any

from app.services.candidate_workspace import workspace_service
from app.repositories.store import store
from app.services.instrument_snapshot import (
    require_instrument_snapshot,
)
from app.repositories.runtime import (
    session_repository,
)


def _wait_for_event(session_id: str, event_type: str, *, min_count: int = 1, timeout_seconds: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        count = sum(1 for event in session_repository.list_events(session_id) if event["event_type"] == event_type)
        if count >= min_count:
            return
        time.sleep(0.5)
    raise RuntimeError(f"timed out waiting for event {event_type} count>={min_count}")


def _event_counts(session_id: str) -> dict[str, int]:
    return dict(Counter(event["event_type"] for event in session_repository.list_events(session_id)))


def _wait_for_workspace_message(
    session_id: str,
    *,
    role: str,
    min_count: int,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        matches = [
            message
            for message in workspace_service.list_messages(session_id)
            if message.get("role") == role
        ]
        if len(matches) >= min_count:
            return matches[-1]
        time.sleep(0.5)
    raise RuntimeError(
        f"timed out waiting for workspace message role={role} count>={min_count}"
    )


def _wait_for_applied_changeset(
    session_id: str,
    *,
    excluded_ids: set[str],
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        for changeset in store.candidate_workspace_change_sets.values():
            if (
                str(changeset["session_id"]) == session_id
                and changeset["status"] == "applied"
                and str(changeset["changeset_id"]) not in excluded_ids
            ):
                return changeset
        time.sleep(0.5)
    raise RuntimeError("timed out waiting for a new applied Change Set")


def _wait_for_artifact_groups(
    session_id: str,
    *,
    timeout_seconds: float = 20.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        artifacts = workspace_service.list_artifacts(session_id)
        sources = [
            artifact
            for artifact in artifacts
            if artifact.get("status") in {"source", "read_only"}
        ]
        outputs = [
            artifact
            for artifact in artifacts
            if artifact.get("status")
            in {"active", "candidate_owned", "generated_evidence"}
        ]
        if sources and outputs:
            return sources[0], outputs[0]
        time.sleep(0.5)
    raise RuntimeError("timed out waiting for seeded Source and Output artifacts")


def _wait_for_selection_projection(
    session_id: str,
    *,
    tenant_id: str,
    expected: dict[str, str],
    timeout_seconds: float = 20.0,
) -> list[dict[str, Any]]:
    from app.services.cowork_brief import cowork_deliverable_progress

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        session = session_repository.get_session(session_id)
        if session is None:
            raise RuntimeError("selection QA session disappeared")
        rows = cowork_deliverable_progress(
            require_instrument_snapshot(session.instrument_snapshot),
            session_id=session_id,
            tenant_id=tenant_id,
        )
        selected = {
            str(row["key"]): str(row["selected_artifact_id"])
            for row in rows
            if row.get("selected_artifact_id") is not None
        }
        if selected == expected:
            return rows
        time.sleep(0.5)
    raise RuntimeError(f"timed out waiting for deliverable selection {expected}")


def _wait_for_artifact_revision(
    artifact_id: str,
    *,
    content: str,
    minimum_revision_number: int,
    timeout_seconds: float = 20.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        artifact = workspace_service.get_artifact(artifact_id)
        revision = artifact["latest_revision"]
        if (
            revision["revision_number"] >= minimum_revision_number
            and revision["content"] == content
        ):
            return artifact
        time.sleep(0.25)
    raise RuntimeError(
        f"timed out waiting for artifact {artifact_id} revision "
        f">={minimum_revision_number}"
    )
