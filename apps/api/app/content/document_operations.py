from __future__ import annotations



from typing import Any


from app.schemas.documents import (
    CandidateWorkspaceDocumentError,
    validate_document_v1,
)


def _marked_markdown(text: str, marks: list[dict[str, Any]]) -> str:
    # Closing delimiters sort before opening ones at a shared offset.
    inserts = sorted(
        (
            _utf16_index(text, mark[edge]),
            order,
            "**" if mark["type"] == "bold" else "*",
        )
        for mark in marks
        for edge, order in (("end_utf16", 0), ("start_utf16", 1))
    )
    parts: list[str] = []
    cursor = 0
    for index, _order, delimiter in inserts:
        parts.append(text[cursor:index])
        parts.append(delimiter)
        cursor = index
    parts.append(text[cursor:])
    return "".join(parts)


def document_v1_to_markdown(document: dict[str, Any]) -> str:
    """Decompile document_v1 into the Markdown that compile_document_v1 parses."""
    sections: list[str] = []
    ordered_number = 0
    blocks = validate_document_v1(document)["blocks"]
    index = 0
    while index < len(blocks):
        block = blocks[index]
        block_type = block["block_type"]
        attributes = block["attributes"]
        text = _marked_markdown(block["text"], block["marks"])
        joins_previous = False
        if block_type == "heading":
            line = f"{'#' * attributes['level']} {text}"
        elif block_type == "list_item":
            previous = blocks[index - 1] if index else None
            joins_previous = previous is not None and previous["block_type"] == "list_item"
            if attributes["list_type"] == "ordered":
                continued = joins_previous and previous["attributes"]["list_type"] == "ordered"
                ordered_number = ordered_number + 1 if continued else 1
                marker = f"{ordered_number}."
            else:
                marker = "-"
            line = f"{'  ' * attributes['level']}{marker} {text}"
        elif block_type == "divider":
            line = "---"
        elif block_type == "email_header":
            line = f"{attributes['field'].capitalize()}: {text}"
        elif text:
            line = text
        else:
            index += 1
            continue
        if joins_previous:
            sections[-1] += f"\n{line}"
        else:
            sections.append(line)
        index += 1
    return "\n\n".join(sections)


def _utf16_index(text: str, offset: int) -> int:
    utf16_offset = 0
    for index, character in enumerate(text):
        if utf16_offset == offset:
            return index
        utf16_offset += len(character.encode("utf-16-le")) // 2
    if utf16_offset == offset:
        return len(text)
    raise CandidateWorkspaceDocumentError("document_range_invalid")
