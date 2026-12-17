"""Current workspace read results from earlier Assistant turns."""

from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from typing import Any

from app.repositories.store import store
from app.services.ai_assistant_tools import _artifact_read_result
from app.services.assistant_read_truncation import _truncate_read_result


def _read_text_bytes(result: dict[str, Any]) -> bytes | None:
    content = result.get("content")
    if not isinstance(content, str):
        return None
    encoded = content.encode("utf-8")
    returned = result.get("truncation", {}).get("content_bytes_returned")
    return encoded[:returned]


def read_results(result: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield individual successful reads, whether requested alone or in a group."""
    for file in result.get("files", [result]):
        if file.get("ok") is not False:
            yield file


def list_prior_read_results(
    *,
    tenant_id: str,
    session_id: str,
    exclude_assistant_turn_id: str,
    visible_artifacts: list[dict[str, Any]],
    exclude_artifact_ids: frozenset[str] = frozenset(),
    preloaded_reads: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Carry current reads and read-equivalent results for earlier applied changes."""
    current_revision_ids = {
        str(artifact["artifact_id"]): str(artifact["latest_revision_id"])
        for artifact in visible_artifacts
        if artifact.get("latest_revision_id")
    }
    rows = [
        row
        for row in store.candidate_workspace_tool_invocations.values_where(
            tenant_id=tenant_id, session_id=session_id, tool_name="read", status="completed",
        )
        if str(row.get("assistant_turn_id")) != exclude_assistant_turn_id
        and isinstance(row.get("result"), dict)
    ]
    rows.sort(
        key=lambda row: (
            row.get("completed_at") or row.get("updated_at") or row.get("created_at"),
            str(row.get("invocation_id") or ""),
        )
    )
    preloaded = {str(result["artifact_id"]): result for result in preloaded_reads or ()}
    latest_by_range: dict[tuple[str, int], dict[str, Any]] = {}
    for result in (file for row in rows for file in read_results(row["result"])):
        artifact_id = str(result.get("artifact_id") or "")
        revision_id = str(result.get("revision_id") or "")
        if (
            artifact_id
            and artifact_id not in exclude_artifact_ids
            and revision_id == current_revision_ids.get(artifact_id)
        ):
            offset = result.get("content_offset", 0)
            supplied = preloaded.get(artifact_id)
            if supplied is not None and supplied.get("revision_id") == revision_id:
                if not supplied.get("truncated"):
                    continue
                returned = result.get("truncation", {}).get("content_bytes_returned")
                if returned is None and isinstance(result.get("content"), str):
                    returned = len(result["content"].encode("utf-8"))
                if returned is not None and offset + returned <= supplied["truncation"]["content_bytes_returned"]:
                    continue
            range_offset = offset if result.get("status") == "source" else 0
            prior = latest_by_range.get((artifact_id, range_offset))
            # Grouped reads can return a shorter head for a revision we have already seen.
            if prior is not None and "content_offset" not in prior and "content_offset" not in result:
                if result.get("truncated") and (
                    not prior.get("truncated")
                    or prior["truncation"]["content_bytes_returned"] >= result["truncation"]["content_bytes_returned"]
                ):
                    continue
            latest_by_range[artifact_id, range_offset] = deepcopy(result)

    default_reads = []
    for artifact in visible_artifacts:
        artifact_id = str(artifact["artifact_id"])
        latest = artifact.get("latest_revision")
        if (
            artifact_id not in current_revision_ids
            or artifact_id in exclude_artifact_ids
            or not isinstance(latest, dict)
            or latest.get("created_by_actor") != "assistant"
            or not latest.get("created_from_changeset_id")
        ):
            continue
        supplied = preloaded.get(artifact_id)
        if supplied is not None and supplied.get("revision_id") == current_revision_ids[artifact_id]:
            continue
        prior = latest_by_range.get((artifact_id, 0))
        if prior is not None and "content_offset" not in prior:
            if not prior.get("truncated"):
                continue
            # An applied write entitles the next turn to the full single-file read budget.
            del latest_by_range[artifact_id, 0]
            prior = None

        default = _truncate_read_result(_artifact_read_result(artifact))
        if prior is not None:
            offset = prior["content_offset"]
            head = _read_text_bytes(default)
            page = _read_text_bytes(prior)
            if head is not None and page is not None:
                if offset == 0 and page.startswith(head):
                    continue
                if head[offset:offset + len(page)] == page:
                    del latest_by_range[artifact_id, 0]
        default_reads.append(default)

    return sorted(
        [*default_reads, *latest_by_range.values()],
        key=lambda result: (
            str(result.get("path") or ""),
            str(result.get("artifact_id") or ""),
            result.get("content_offset", 0),
        ),
    )
