"""Reviewer-facing text for a stored final_response, with offsets back to it.

Before scorer 0.35.0, render_cowork_submission stored each document_v1
deliverable as indented, key-sorted JSON. That text stays as stored because
evidence hashes and reviewer highlight offsets point into it. Reviewers read
its block text instead, and offsets translate between the two.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import json
import re

from app.schemas.documents import (
    CandidateWorkspaceDocumentError,
    is_document_v1,
    validate_document_v1,
)

_ARTIFACT_BODY = re.compile(r"^### Artifact: [^\n]*\n\n", re.M)
_NEXT_DELIVERABLE = "\n\n## Deliverable: "


@dataclass(frozen=True)
class SubmissionDisplay:
    text: str
    # raw_offsets[i] is the stored offset of display boundary i (len(text) + 1 entries).
    raw_offsets: tuple[int, ...]

    def to_raw(self, display_offset: int) -> int:
        return self.raw_offsets[display_offset]

    def to_display(self, raw_offset: int) -> int:
        return bisect_left(self.raw_offsets, raw_offset)


def _legacy_block_texts(body: str) -> list[tuple[str, int]] | None:
    """Block texts of a legacy JSON body with each value's offset in the body."""
    if not body.startswith("{"):
        return None
    try:
        document = json.loads(body)
        if not is_document_v1(document):
            return None
        validate_document_v1(document)
    except (ValueError, CandidateWorkspaceDocumentError):
        return None
    if json.dumps(document, indent=2, sort_keys=True, default=str) != body:
        return None
    texts: list[tuple[str, int]] = []
    cursor = 0
    for block in document["blocks"]:
        if not block["text"]:
            continue
        encoded = f'"text": {json.dumps(block["text"])}'
        position = body.find(encoded, cursor)
        if position == -1:
            return None
        value_start = position + len('"text": "')
        texts.append((block["text"], value_start))
        cursor = position + len(encoded)
    return texts


def submission_display(final_response: str) -> SubmissionDisplay:
    parts: list[str] = []
    offsets: list[int] = []

    def keep(raw_start: int, raw_end: int) -> None:
        parts.append(final_response[raw_start:raw_end])
        offsets.extend(range(raw_start, raw_end))

    cursor = 0
    for match in _ARTIFACT_BODY.finditer(final_response):
        body_start = match.end()
        next_section = final_response.find(_NEXT_DELIVERABLE, body_start)
        body_end = len(final_response) if next_section == -1 else next_section
        texts = _legacy_block_texts(final_response[body_start:body_end])
        if texts is None:
            continue
        keep(cursor, body_start)
        for index, (text, body_offset) in enumerate(texts):
            value_start = body_start + body_offset
            if index:
                # Separators map forward to the next block's first stored character.
                parts.append("\n\n")
                offsets.extend((value_start, value_start))
            raw = value_start
            for character in text:
                parts.append(character)
                offsets.append(raw)
                raw += len(json.dumps(character)) - 2
        cursor = body_end
    keep(cursor, len(final_response))
    offsets.append(len(final_response))
    return SubmissionDisplay(text="".join(parts), raw_offsets=tuple(offsets))
