"""Byte limits and truncation for Assistant read and grep results."""

from __future__ import annotations

import json
from typing import Any

from app.content.formats import FormatError, resolve_format
from app.services.candidate_workspace_read_tool import reads_as_projection

MAX_ASSISTANT_TOOL_RESULT_BYTES = 32_000
MAX_ASSISTANT_READ_RESULT_BYTES = 64_000
_READ_RESULT_HEADROOM_BYTES = 256


class AssistantToolError(ValueError):
    pass


def resolve_tool_format(artifact: dict[str, Any], revision: dict[str, Any]):
    try:
        return resolve_format(artifact, revision)
    except FormatError as exc:
        raise AssistantToolError(str(exc)) from exc


def _canonical_result_bytes(result: Any) -> bytes:
    return json.dumps(
        result,
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    ).encode("utf-8")


def _truncation_marker(returned_bytes: int, total_bytes: int, offset: int = 0) -> dict[str, Any]:
    # The notice names the byte position where the next read starts.
    return {
        "content_bytes_returned": returned_bytes,
        "content_bytes_total": total_bytes,
        "notice": (
            f"[Content truncated at {offset + returned_bytes} bytes of "
            f"{total_bytes} total.]"
        ),
    }


def _read_result_with_content_prefix(
    result: dict[str, Any],
    content_prefix: str,
    *,
    total_bytes: int,
    offset: int = 0,
) -> dict[str, Any]:
    returned_bytes = len(content_prefix.encode("utf-8"))
    truncation = _truncation_marker(returned_bytes, total_bytes, offset)
    separator = "" if not content_prefix or content_prefix.endswith("\n") else "\n"
    return {
        **result,
        "content": f"{content_prefix}{separator}{truncation['notice']}",
        "truncated": True,
        "truncation": truncation,
    }


def _prefer_text_boundary(prefix: str) -> str:
    search_start = max(0, len(prefix) - 1_024)
    for boundary in ("\n\n", "\n"):
        index = prefix.rfind(boundary, search_start)
        if index > 0:
            return prefix[: index + len(boundary)]
    return prefix


def _read_range(arguments: dict[str, Any]) -> tuple[int, int | None] | None:
    """The read tool's offset and length (H14 paged read), or None when either is not a valid whole number."""
    offset, length = arguments.get("offset", 0), arguments.get("length")
    for value, minimum in ((offset, 0), (1 if length is None else length, 1)):
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            return None
    return offset, length


def _read_window(text: str, offset: int, length: int | None) -> str | None:
    """The whole characters of text from byte offset, within length bytes; None when the window is invalid."""
    encoded = text.encode("utf-8")
    # A continuation byte at offset means the offset splits a character.
    if offset > len(encoded) or (offset < len(encoded) and 0x80 <= encoded[offset] < 0xC0):
        return None
    # A length that ends inside a character returns the whole characters before it; a part
    # without one whole character would never advance.
    content = encoded[offset:None if length is None else offset + length].decode("utf-8", "ignore")
    return None if offset < len(encoded) and not content else content


def _fitted_read(result: dict[str, Any], content: str, *, total_bytes: int, offset: int, paged: bool,
                 budget: int) -> dict[str, Any] | None:
    """The read result for content within budget: whole when a paged part ends the file and fits, else its
    longest prefix with a truncation notice. None when a paged part cannot hold one character."""
    whole = {**result, "content": content}
    if paged and offset + len(content.encode("utf-8")) == total_bytes and (
            len(_canonical_result_bytes(whole)) <= budget):
        return whole
    target_bytes = budget - _READ_RESULT_HEADROOM_BYTES
    low = 0
    high = len(content)
    while low < high:
        midpoint = (low + high + 1) // 2
        candidate = _read_result_with_content_prefix(
            result,
            content[:midpoint],
            total_bytes=total_bytes,
            offset=offset,
        )
        if len(_canonical_result_bytes(candidate)) <= target_bytes:
            low = midpoint
        else:
            high = midpoint - 1
    prefix = content if paged and low == len(content) else _prefer_text_boundary(content[:low])
    if paged and not prefix:
        return None
    return _read_result_with_content_prefix(
        result,
        prefix,
        total_bytes=total_bytes,
        offset=offset,
    )


def _truncate_read_result(
    result: dict[str, Any], *, offset: int = 0, length: int | None = None,
    budget: int = MAX_ASSISTANT_READ_RESULT_BYTES,
) -> dict[str, Any]:
    """Return a read within the per-call budget; offset and length select a byte range of the read text."""
    spec = resolve_tool_format(result, result)  # An unknown format fails at any size.
    paged = offset != 0 or length is not None
    if not paged and not reads_as_projection(result) and len(_canonical_result_bytes(result)) <= budget:
        return result
    text = spec.read_text(result.get("content"))
    result = {**result, "content": text, **({"content_offset": offset} if paged else {})}
    if not paged and len(_canonical_result_bytes(result)) <= budget:
        return result
    content = _read_window(text, offset, length) if paged else text
    fitted = None if content is None else _fitted_read(
        result, content, total_bytes=len(text.encode("utf-8")), offset=offset, paged=paged, budget=budget)
    if fitted is None:
        raise AssistantToolError("read_range_invalid")
    return fitted


def _truncate_grep_result(result: dict[str, Any]) -> dict[str, Any]:
    if len(_canonical_result_bytes(result)) <= MAX_ASSISTANT_TOOL_RESULT_BYTES:
        return result
    matches = result.get("matches")
    if not isinstance(matches, list):
        return result
    total_bytes = sum(
        len(str(match.get("line") or "").encode("utf-8"))
        for match in matches
        if isinstance(match, dict)
    )
    target_bytes = MAX_ASSISTANT_TOOL_RESULT_BYTES - _READ_RESULT_HEADROOM_BYTES
    kept: list[Any] = []
    returned_bytes = 0
    for match in matches:
        line_bytes = (
            len(str(match.get("line") or "").encode("utf-8"))
            if isinstance(match, dict)
            else 0
        )
        candidate_returned_bytes = returned_bytes + line_bytes
        candidate = {
            **result,
            "matches": [*kept, match],
            "truncated": True,
            "truncation": _truncation_marker(
                candidate_returned_bytes,
                total_bytes,
            ),
        }
        if len(_canonical_result_bytes(candidate)) > target_bytes:
            break
        kept.append(match)
        returned_bytes = candidate_returned_bytes
    return {
        **result,
        "matches": kept,
        "truncated": True,
        "truncation": _truncation_marker(returned_bytes, total_bytes),
    }
