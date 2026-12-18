"""Read selectors, per-file refusals and the combined read budget."""

from collections.abc import Callable
from typing import Any

from app.services.assistant_read_truncation import (
    MAX_ASSISTANT_READ_RESULT_BYTES,
    AssistantToolError,
    _canonical_result_bytes,
    _truncate_read_result,
)
from app.services.candidate_workspace_read_tool import MAX_READ_PATHS

_RECOVERABLE_READ_TOOL_ERROR_MESSAGES = {
    "read_paths_invalid": (
        f"Send paths alone as a list of 2 to {MAX_READ_PATHS} distinct paths from the Visible workspace JSON. "
        "Each path has 1 to 256 characters, no leading slash and no '..' part. "
        "For one file or a range, send path with optional offset and length."
    ),
    "artifact_selector_invalid": (
        "Send exactly one of artifact_id or path. Copy it from the Visible workspace JSON. "
        "A path has 1 to 256 characters, no leading slash and no '..' part."
    ),
    "artifact_not_visible": (
        "No visible file has that artifact_id or path. "
        "Copy one from the Visible workspace JSON and read again."
    ),
    "read_range_invalid": (
        "Send offset as a whole number from 0 to the file size, such as the position in a part's notice. "
        "Send length as a whole number of 4 or more, because one character can take 4 bytes, or leave it out."
    ),
    "glob_pattern_invalid": (
        "Send a pattern of 1 to 256 characters with no leading slash and no '..' part."
    ),
    "grep_query_invalid": "Send a query of 1 to 512 characters that is not only spaces.",
    "grep_path_pattern_invalid": (
        "Send a path_pattern of 1 to 256 characters with no leading slash "
        "and no '..' part, or leave it out."
    ),
    "grep_max_results_invalid": (
        "Send max_results as a whole number from 1 to 100, or leave it out."
    ),
}
SOURCE_NOT_ATTACHED_MESSAGE = (
    "{path} is not attached. Name it, ask the user to attach it, and answer from the attached sources."
)


def recoverable_read_message(code: str, path: str) -> str | None:
    if code == "source_not_attached":
        return SOURCE_NOT_ATTACHED_MESSAGE.format(path=path)
    return _RECOVERABLE_READ_TOOL_ERROR_MESSAGES.get(code)


def _validate_artifact_pattern(value: Any, *, field_name: str) -> str:
    pattern = str(value or "").strip().replace("\\", "/")
    if not pattern or len(pattern) > 256:
        raise AssistantToolError(f"{field_name}_invalid")
    if pattern.startswith("/") or any(part == ".." for part in pattern.split("/")):
        raise AssistantToolError(f"{field_name}_invalid")
    return pattern


def batch_paths(arguments: dict[str, Any]) -> list[str]:
    raw = arguments["paths"]
    if (
        arguments.keys() != {"paths"}
        or not isinstance(raw, list)
        or not 2 <= len(raw) <= MAX_READ_PATHS
        or not all(isinstance(path, str) for path in raw)
    ):
        raise AssistantToolError("read_paths_invalid")
    paths = [_validate_artifact_pattern(path, field_name="read_paths") for path in raw]
    if len(paths) != len(set(paths)):
        raise AssistantToolError("read_paths_invalid")
    return paths


def read_batch(
    paths: list[str], read: Callable[[str], dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    originals = {}
    files = []
    for path in paths:
        try:
            originals[path] = read(path)
            # Measure the single-read payload, including any projection, before splitting the budget.
            item = _truncate_read_result(originals[path])
            if item.get("truncation", {}).get("content_bytes_returned") == 0:
                # No character fits even with the entire single-read budget.
                item = {
                    "path": path, "ok": False, "error_code": "assistant_workspace_tool_result_too_large",
                    "message": "File metadata leaves no room to read this file, even on its own.",
                }
            files.append(item)
        except AssistantToolError as exc:
            code = str(exc).partition(":")[0]
            message = recoverable_read_message(code, path)
            if message is None:
                raise
            files.append({"path": path, "ok": False, "error_code": code, "message": message})

    # Charge the envelope and separators once. Smaller files leave their spare bytes to longer files.
    remaining = MAX_ASSISTANT_READ_RESULT_BYTES - len(_canonical_result_bytes({"files": []})) - 2 * (len(files) - 1)
    sizes = sorted((len(_canonical_result_bytes(item)), i) for i, item in enumerate(files))
    for rank, (size, i) in enumerate(sizes):
        budget = remaining // (len(files) - rank)
        if size > budget:
            item = _truncate_read_result(originals[paths[i]], budget=budget)
            size = len(_canonical_result_bytes(item))
            if size > budget or item.get("truncation", {}).get("content_bytes_returned") == 0:
                # Large metadata can leave no space for a first character. Retry this path alone.
                item = {
                    "path": paths[i], "ok": False, "error_code": "read_batch_item_too_large",
                    "message": "This file exceeds its share of the read limit. Read this path alone.",
                }
                size = len(_canonical_result_bytes(item))
            files[i] = item
        remaining -= size
    return {"files": files}
