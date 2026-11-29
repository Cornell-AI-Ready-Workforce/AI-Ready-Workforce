from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from app.content.candidate_workspace_identity import workspace_content_hash


MAX_DOCUMENT_BLOCKS = 500
MAX_DOCUMENT_TEXT_CHARS = 200_000
MAX_DOCUMENT_MARKS_PER_BLOCK = 100


class CandidateWorkspaceDocumentError(ValueError):
    pass


_PRESENTATION_TYPES = {"document", "email"}


def check_document_presentation(presentation_type: Any) -> None:
    if presentation_type in ("thread", "table"):
        raise CandidateWorkspaceDocumentError("document_presentation_unsupported")


def check_document_blocks(blocks: Any) -> None:
    if isinstance(blocks, list) and any(
        isinstance(block, dict) and block.get("block_type") == "table_cell" for block in blocks
    ):
        raise CandidateWorkspaceDocumentError("document_block_unsupported")


class _ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DocumentPresentation(_ClosedModel):
    pass


class DocumentMark(_ClosedModel):
    type: Literal["bold", "italic"]
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_range_order(self) -> DocumentMark:
        if self.end_utf16 <= self.start_utf16:
            raise ValueError("mark range must be increasing")
        return self


class EmptyBlockAttributes(_ClosedModel):
    pass


class HeadingBlockAttributes(_ClosedModel):
    level: int = Field(ge=1, le=6)


class ListItemBlockAttributes(_ClosedModel):
    list_type: Literal["bullet", "ordered"]
    level: int = Field(ge=0, le=5)


class EmailHeaderBlockAttributes(_ClosedModel):
    field: Literal["from", "to", "cc", "bcc", "subject", "date"]


class _DocumentBlock(_ClosedModel):
    block_id: str = Field(min_length=1, max_length=100)
    text: str = Field(max_length=MAX_DOCUMENT_TEXT_CHARS)
    marks: list[DocumentMark] = Field(max_length=MAX_DOCUMENT_MARKS_PER_BLOCK)

    @model_validator(mode="after")
    def validate_block_id(self) -> _DocumentBlock:
        if self.block_id != self.block_id.strip() or any(
            ord(character) < 32 for character in self.block_id
        ):
            raise ValueError("block id must be opaque non-whitespace text")
        return self


class HeadingBlock(_DocumentBlock):
    block_type: Literal["heading"]
    attributes: HeadingBlockAttributes


class ParagraphBlock(_DocumentBlock):
    block_type: Literal["paragraph"]
    attributes: EmptyBlockAttributes


class ListItemBlock(_DocumentBlock):
    block_type: Literal["list_item"]
    attributes: ListItemBlockAttributes


class EmailHeaderBlock(_DocumentBlock):
    block_type: Literal["email_header"]
    attributes: EmailHeaderBlockAttributes


class DividerBlock(_DocumentBlock):
    block_type: Literal["divider"]
    attributes: EmptyBlockAttributes

    @model_validator(mode="after")
    def validate_empty_body(self) -> DividerBlock:
        if self.text or self.marks:
            raise ValueError("divider blocks cannot carry text or marks")
        return self


DocumentBlock = Annotated[
    HeadingBlock
    | ParagraphBlock
    | ListItemBlock
    | EmailHeaderBlock
    | DividerBlock,
    Field(discriminator="block_type"),
]
def _utf16_boundaries(text: str) -> set[int]:
    boundaries = {0}
    offset = 0
    for character in text:
        offset += len(character.encode("utf-16-le")) // 2
        boundaries.add(offset)
    return boundaries


def _validate_marks(text: str, marks: list[DocumentMark]) -> None:
    boundaries = _utf16_boundaries(text)
    for mark in marks:
        if mark.start_utf16 not in boundaries or mark.end_utf16 not in boundaries:
            raise ValueError("mark range must align to UTF-16 code-point boundaries")
    for index, left in enumerate(marks):
        for right in marks[index + 1 :]:
            overlap = max(left.start_utf16, right.start_utf16) < min(
                left.end_utf16,
                right.end_utf16,
            )
            if not overlap:
                continue
            if left.type == right.type:
                raise ValueError("same-type marks cannot overlap")
            left_contains_right = (
                left.start_utf16 <= right.start_utf16
                and left.end_utf16 >= right.end_utf16
            )
            right_contains_left = (
                right.start_utf16 <= left.start_utf16
                and right.end_utf16 >= left.end_utf16
            )
            if not left_contains_right and not right_contains_left:
                raise ValueError("marks cannot cross")


class DocumentV1(_ClosedModel):
    schema_version: Literal["document_v1"]
    presentation_type: Literal["document", "email"]
    presentation: DocumentPresentation
    blocks: list[DocumentBlock] = Field(min_length=1, max_length=MAX_DOCUMENT_BLOCKS)

    @model_validator(mode="after")
    def validate_document(self) -> DocumentV1:
        ids = [block.block_id for block in self.blocks]
        if len(ids) != len(set(ids)):
            raise ValueError("block ids must be unique")
        if sum(len(block.text) for block in self.blocks) > MAX_DOCUMENT_TEXT_CHARS:
            raise ValueError("document text exceeds the size limit")
        for block in self.blocks:
            _validate_marks(block.text, block.marks)
        return self


def validate_document_v1(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        check_document_presentation(content.get("presentation_type"))
        check_document_blocks(content.get("blocks"))
    try:
        document = DocumentV1.model_validate(content)
    except ValidationError as exc:
        raise CandidateWorkspaceDocumentError("document_invalid") from exc
    return document.model_dump(mode="json")


def is_document_v1(content: Any) -> bool:
    return isinstance(content, dict) and content.get("schema_version") == "document_v1"


def document_content_hash(content: Any) -> str:
    return workspace_content_hash(validate_document_v1(content))
