"""Current workspace read results from earlier Assistant turns."""

from __future__ import annotations

from collections.abc import Iterator
from copy import deepcopy
from dataclasses import replace
from typing import Any

from app.content.candidate_workspace_identity import canonical_tool_result
from app.providers.contracts import AssistantToolExchange
from app.repositories.store import store
from app.services.assistant_changeset_errors import refreshed_stale_result, unread_file_result
from app.services.candidate_workspace import READ_ONLY_ARTIFACT_STATUSES, workspace_service
from app.services.candidate_workspace_read_tool import reads_as_projection
from app.services.ai_assistant_tools import AssistantChangesetCompileError, _artifact_read_result
from app.services.assistant_read_truncation import MAX_ASSISTANT_TOOL_RESULT_BYTES, _truncate_read_result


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


def stale_read_context(
    session_id: str, history: tuple[AssistantToolExchange, ...],
) -> tuple[AssistantToolExchange, ...]:
    """Include a fresh output in the next request only. Leave the failed tool receipt unchanged."""
    if not history or history[-1].output.get("error_code") != "stale_base_revision":
        return history
    failed = history[-1]
    key = {"edit": "changes", "write": "files"}.get(failed.tool_name)
    entries = failed.arguments.get(key) if key else None
    if not isinstance(entries, list) or len(entries) != 1:
        return history
    target = entries[0]
    path = target["path"]
    base = target.get("base_revision_id", failed.arguments.get("base_revision_id"))
    if not path.startswith("outputs/") or not base:
        return history
    prior = next((
        item for call in reversed(history[:-1]) if call.tool_name == "read"
        for item in read_results(call.output)
        if item.get("path") == path and item.get("revision_id") == base
        and item.get("status") not in READ_ONLY_ARTIFACT_STATUSES
        and isinstance(item.get("content"), str) and not reads_as_projection(item)
        and not item.get("truncated") and not item.get("content_offset")
    ), None)
    if prior is None:
        return history
    for artifact in workspace_service.list_artifacts(session_id):
        if artifact["artifact_id"] != prior["artifact_id"] or artifact["status"] in READ_ONLY_ARTIFACT_STATUSES:
            continue
        file = _artifact_read_result(artifact)
        if (file["path"] != path or file["revision_id"] in (None, base)
                or not isinstance(file["content"], str) or reads_as_projection(file)):
            return history
        current = _truncate_read_result(file)
        if current.get("truncated"):
            return history
        output = refreshed_stale_result(failed.tool_name, current)
        if len(canonical_tool_result(output).encode()) <= MAX_ASSISTANT_TOOL_RESULT_BYTES:
            return (*history[:-1], replace(failed, output=output))
    return history


def check_write_reads(
    operations: tuple[dict[str, Any], ...],
    carried: list[dict[str, Any]],
    history: tuple[AssistantToolExchange, ...],
) -> None:
    """A whole-file replacement needs contiguous read coverage through EOF for this revision."""
    # A stale write or edit can expose a complete current read on the immediate retry only.
    latest = history[-1].output if history else {}
    refreshed = latest.get("current_file") if latest.get("error_code") == "stale_base_revision" else None
    pages = [*carried, *(file for step in history if step.tool_name == "read" for file in read_results(step.output))]
    pages.sort(key=lambda page: page.get("content_offset", 0))
    for op in operations:
        if op["operation_type"] != "update_artifact":
            continue
        path = op["operation_payload"]["metadata"]["path"]
        if refreshed and refreshed["path"] == path and refreshed["revision_id"] == op["base_revision_id"]:
            continue
        offset = 0
        for page in pages:
            start = page.get("content_offset", 0)
            if (page.get("artifact_id") != op["target_artifact_id"] or page.get("revision_id") != op["base_revision_id"]
                    or start > offset or not isinstance(page.get("content"), str) or reads_as_projection(page)):
                continue
            if not page.get("truncated"):
                break  # The read reached EOF and overlaps the prefix already seen.
            # The content includes a notice after the last complete UTF-8 character.
            offset = max(offset, start + page["truncation"]["content_bytes_returned"])
        else:
            raise AssistantChangesetCompileError("write_requires_read", result=unread_file_result(path, offset))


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
            if prior is not None and prior.get("content_offset", 0) == offset:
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
