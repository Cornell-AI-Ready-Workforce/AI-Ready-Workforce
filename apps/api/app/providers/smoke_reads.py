"""Smoke-provider reads of the tool history: the latest read of a file, the part of a long file read
so far (the read tool pages a file past its per-call budget, H14), the file a context chip names, a
refused change, and the descriptions of the sources read."""

from __future__ import annotations

import re
from typing import Any

from app.providers.contracts import AssistantToolExchange
from app.providers.smoke_html_edits import chip_matches, html_mode, window_title


def _reads(target: dict[str, Any], tool_history: tuple[AssistantToolExchange, ...]) -> list[dict[str, Any]]:
    """The outputs of every read of `target`, oldest first: the call and its result both name it."""
    target_id = str(target.get("artifact_id") or "")
    target_path = str(target.get("path") or "")

    def names(item: dict[str, Any]) -> bool:
        return (bool(target_id) and str(item.get("artifact_id") or "") == target_id) or (
            bool(target_path) and str(item.get("path") or "") == target_path)

    return [exchange.output for exchange in tool_history
            if exchange.tool_name == "read" and names(exchange.arguments) and names(exchange.output)]


def matching_read(target: dict[str, Any], tool_history: tuple[AssistantToolExchange, ...]) -> dict[str, Any] | None:
    reads = _reads(target, tool_history)
    return reads[-1] if reads else None


def read_window(
    target: dict[str, Any], tool_history: tuple[AssistantToolExchange, ...],
) -> tuple[dict[str, Any] | None, int | None]:
    """The latest read of `target` from its start, with the later parts of that read appended in order,
    and the offset of the next part (None once the window holds the whole file).

    Only parts after the latest read from offset 0, and of its revision, count. A window that does not
    hold the whole file carries `window: True`; the caller reads on only while it needs more."""
    reads = _reads(target, tool_history)
    starts = [index for index, read in enumerate(reads) if read.get("content_offset", 0) == 0]
    if not starts:
        return None, None
    first = reads[starts[-1]]
    if not first.get("truncated"):
        return first, None
    parts = {read.get("content_offset", 0): read for read in reads[starts[-1]:]
             if read.get("revision_id") == first.get("revision_id")}
    text, offset, whole = b"", 0, False
    while (part := parts.get(offset)) is not None:
        content = str(part["content"]).encode("utf-8")
        if not part.get("truncated"):
            text, whole = text + content, True
            break
        returned = part["truncation"]["content_bytes_returned"]
        text, offset = text + content[:returned], offset + returned
    read = {key: value for key, value in first.items() if key not in ("truncated", "truncation")}
    return {**read, "content": text.decode("utf-8"), **({} if whole else {"window": True})}, None if whole else offset


def chip_target(
    files: list[dict[str, Any]], chip: tuple[str, str, str], tool_history: tuple[AssistantToolExchange, ...] | None,
) -> dict[str, Any]:
    """The one HTML file a chip names: its element under its label, or for a file read only in part
    its label alone. A file not read yet is returned for a read; several matches mean no edit."""
    label, element_id, quote = chip
    matches = []
    for file in (artifact for artifact in files if html_mode(artifact)):
        read = read_window(file, tool_history)[0] if tool_history is not None else file.get("latest_revision", {})
        if read is None:
            return file
        content, title = read.get("content"), str(file.get("title") or "")
        if not isinstance(content, str):
            continue
        if (window_title(content, label, title) if read.get("window")
                else chip_matches(content, html_mode(file) or "", element_id, label, title)):
            matches.append(file)
    return {**matches[0], "element_id": element_id, "quote": quote} if len(matches) == 1 else {}


def refused_change(tool_history: tuple[AssistantToolExchange, ...]) -> bool:
    """The last call was a change the workspace refused; the smoke provider replies instead of
    repeating it, so the refusal message reaches the user as for a real model."""
    return bool(tool_history) and tool_history[-1].tool_name in ("patch", "write") and (
        tool_history[-1].output.get("ok") is False)


def source_description(read_output: dict[str, Any]) -> str:
    content = read_output.get("content")
    if isinstance(content, dict):
        presentation_type = str(content.get("presentation_type") or "document")
        blocks = content.get("blocks")
        texts = [
            str(block.get("text") or "").strip()
            for block in (blocks if isinstance(blocks, list) else [])
            if isinstance(block, dict) and str(block.get("text") or "").strip()
        ]
        focus = texts[0] if texts else "its structured workplace content"
        return f"A {presentation_type} covering {focus}."
    if isinstance(content, str):
        sheet_names = re.findall(r"^##\s+Sheet:\s*(.+)$", content, flags=re.MULTILINE)
        if sheet_names:
            return f"A workbook with {', '.join(name.strip() for name in sheet_names)} sheets."
        first_line = next(
            (line.strip().lstrip("# ") for line in content.splitlines() if line.strip()),
            "the supplied workplace information",
        )
        return f"A source document covering {first_line}."
    return "A candidate-visible source file."


def source_descriptions(
    sources: list[dict[str, Any]],
    tool_history: tuple[AssistantToolExchange, ...],
) -> str:
    lines: list[str] = []
    for source in sources:
        read_output = matching_read(source, tool_history)
        if read_output is None:
            continue
        path = str(source.get("path") or source.get("title") or "source").strip()
        label = path.rsplit("/", 1)[-1]
        lines.append(f"- {label} — {source_description(read_output)}")
    return "\n".join(lines)
