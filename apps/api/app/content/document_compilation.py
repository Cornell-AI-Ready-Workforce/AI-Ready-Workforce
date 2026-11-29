from __future__ import annotations

from copy import deepcopy

import hashlib

import re

from typing import Any

from app.schemas.documents import (
    CandidateWorkspaceDocumentError,
    _PRESENTATION_TYPES,
    check_document_presentation,
    validate_document_v1,
)
_HEADING_LINE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_BULLET_LINE = re.compile(r"^\s*[-*+]\s+(.+)$")
_ORDERED_LINE = re.compile(r"^\s*\d+[.)]\s+(.+)$")
_TABLE_DIVIDER_CELL = re.compile(r"^:?-{3,}:?$")
_EMAIL_HEADER = re.compile(
    r"^(?:\*\*)?(From|To|Cc|Bcc|Sent|Date|Subject):(?:\*\*)?\s*(.*)$",
    re.IGNORECASE,
)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _inline_text(source: str) -> tuple[str, list[dict[str, Any]]]:
    """Remove the supported Markdown delimiters and retain semantic marks."""
    text_parts: list[str] = []
    marks: list[dict[str, Any]] = []
    offset = 0
    index = 0
    while index < len(source):
        if source.startswith("<br>", index) or source.startswith("<br/>", index):
            text_parts.append("\n")
            offset += 1
            index += 4 if source.startswith("<br>", index) else 5
            continue
        delimiter = "**" if source.startswith("**", index) else "*" if source[index] == "*" else None
        if delimiter is not None:
            end = source.find(delimiter, index + len(delimiter))
            if end != -1:
                marked_text = source[index + len(delimiter) : end]
                if marked_text:
                    start = offset
                    text_parts.append(marked_text)
                    offset += _utf16_length(marked_text)
                    marks.append(
                        {
                            "type": "bold" if delimiter == "**" else "italic",
                            "start_utf16": start,
                            "end_utf16": offset,
                        }
                    )
                index = end + len(delimiter)
                continue
        if source[index] == "`":
            end = source.find("`", index + 1)
            if end != -1:
                code = source[index + 1 : end]
                text_parts.append(code)
                offset += _utf16_length(code)
                index = end + 1
                continue
        text_parts.append(source[index])
        offset += _utf16_length(source[index])
        index += 1
    return "".join(text_parts), marks


def _table_cells(line: str) -> list[str] | None:
    stripped = line.strip()
    if not stripped.startswith("|") or not stripped.endswith("|"):
        return None
    return [cell.strip() for cell in stripped[1:-1].split("|")]


def _is_table_divider(cells: list[str]) -> bool:
    return bool(cells) and all(_TABLE_DIVIDER_CELL.fullmatch(cell) for cell in cells)


def _markdown_blocks(lines: list[str]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        heading = _HEADING_LINE.match(line)
        if heading:
            text, marks = _inline_text(heading.group(2))
            blocks.append(
                {
                    "block_type": "heading",
                    "text": text,
                    "attributes": {"level": len(heading.group(1))},
                    "marks": marks,
                }
            )
            index += 1
            continue
        if re.fullmatch(r"\s*---+\s*", line):
            blocks.append(
                {
                    "block_type": "divider",
                    "text": "",
                    "attributes": {},
                    "marks": [],
                }
            )
            index += 1
            continue
        bullet = _BULLET_LINE.match(line)
        ordered = _ORDERED_LINE.match(line)
        if bullet or ordered:
            match = bullet or ordered
            assert match is not None
            text, marks = _inline_text(match.group(1))
            blocks.append(
                {
                    "block_type": "list_item",
                    "text": text,
                    "attributes": {
                        "list_type": "bullet" if bullet else "ordered",
                        "level": 0,
                    },
                    "marks": marks,
                }
            )
            index += 1
            continue
        cells = _table_cells(line)
        if cells is not None:
            if not _is_table_divider(cells):
                text, marks = _inline_text(" · ".join(cells).strip(" ·"))
                blocks.append(
                    {
                        "block_type": "paragraph",
                        "text": text,
                        "attributes": {},
                        "marks": marks,
                    }
                )
            index += 1
            continue
        if line.strip().startswith("```"):
            code_lines: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            blocks.append(
                {
                    "block_type": "paragraph",
                    "text": "\n".join(code_lines),
                    "attributes": {},
                    "marks": [],
                }
            )
            continue

        paragraph_lines = [line]
        index += 1
        while index < len(lines):
            candidate = lines[index]
            if not candidate.strip():
                break
            if (
                _HEADING_LINE.match(candidate)
                or re.fullmatch(r"\s*---+\s*", candidate)
                or _BULLET_LINE.match(candidate)
                or _ORDERED_LINE.match(candidate)
                or _table_cells(candidate) is not None
                or candidate.strip().startswith("```")
            ):
                break
            paragraph_lines.append(candidate)
            index += 1
        text, marks = _inline_text("\n".join(paragraph_lines))
        blocks.append(
            {
                "block_type": "paragraph",
                "text": text,
                "attributes": {},
                "marks": marks,
            }
        )
    return blocks


def _email_blocks(lines: list[str]) -> list[dict[str, Any]]:
    blocks = _markdown_blocks(lines)
    field_names = {"sent": "date"}
    for block in blocks:
        if block["block_type"] != "paragraph" or "\n" in block["text"]:
            continue
        match = _EMAIL_HEADER.match(block["text"])
        if match is None:
            continue
        field = match.group(1).lower()
        block.update(
            {
                "block_type": "email_header",
                "text": match.group(2),
                "attributes": {"field": field_names.get(field, field)},
                "marks": [],
            }
        )
    return blocks


def compile_document_v1(
    content: str,
    *,
    presentation_type: str | None,
    material_id: str,
) -> dict[str, Any]:
    """Compile an explicitly declared authored text projection into document_v1."""
    check_document_presentation(presentation_type)
    if presentation_type not in _PRESENTATION_TYPES:
        raise CandidateWorkspaceDocumentError("document_presentation_invalid")
    if not isinstance(content, str) or not content.strip():
        raise CandidateWorkspaceDocumentError("document_content_required")
    lines = content.splitlines()
    if presentation_type == "email":
        blocks = _email_blocks(lines)
    else:
        blocks = _markdown_blocks(lines)
    if not blocks:
        raise CandidateWorkspaceDocumentError("document_content_required")
    material_scope = hashlib.sha256(material_id.encode("utf-8")).hexdigest()[:12]
    document = {
        "schema_version": "document_v1",
        "presentation_type": presentation_type,
        "presentation": {},
        "blocks": [
            {
                "block_id": f"m-{material_scope}-b-{index:04d}",
                **block,
            }
            for index, block in enumerate(blocks, start=1)
        ],
    }
    return validate_document_v1(document)


def compile_email_draft_v1(
    body_markdown: str,
    *,
    header_values: dict[str, Any],
    existing_document: Any,
    material_id: str,
) -> dict[str, Any]:
    """Compile a compact email envelope without parsing headers from its body."""
    existing = validate_document_v1(existing_document)
    if existing["presentation_type"] != "email":
        raise CandidateWorkspaceDocumentError("document_presentation_invalid")
    header_blocks = [
        block
        for block in existing["blocks"]
        if block["block_type"] == "email_header"
    ]
    editable_fields = [
        block["attributes"]["field"]
        for block in header_blocks
        if block["attributes"]["field"] != "date"
    ]
    if (
        len(editable_fields) != len(set(editable_fields))
        or not set(header_values).issubset(editable_fields)
        or any(not isinstance(value, str) for value in header_values.values())
    ):
        raise CandidateWorkspaceDocumentError("email_draft_headers_invalid")

    body_document = compile_document_v1(
        body_markdown,
        presentation_type="document",
        material_id=material_id,
    )
    material_scope = hashlib.sha256(material_id.encode("utf-8")).hexdigest()[:12]
    compiled_headers = deepcopy(header_blocks)
    for block in compiled_headers:
        field = block["attributes"]["field"]
        if field == "date":
            continue
        if field in header_values:
            block["text"] = header_values[field]
            block["marks"] = []
    body_blocks = deepcopy(body_document["blocks"])
    for index, block in enumerate(body_blocks, start=1):
        block["block_id"] = f"m-{material_scope}-email-body-{index:04d}"
    return validate_document_v1(
        {
            "schema_version": "document_v1",
            "presentation_type": "email",
            "presentation": deepcopy(existing["presentation"]),
            "blocks": [*compiled_headers, *body_blocks],
        }
    )
