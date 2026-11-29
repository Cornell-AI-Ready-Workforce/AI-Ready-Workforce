"""`output_transaction_v1`: candidate saves of `output_html_v1` files (architecture/output-html-v1.md § Edits).

The request and refusal shapes follow `deck_transaction_v1`. `schema_version`
tells the two transaction bodies apart, because both carry `ops`. The server
validator owns the HTML rules; the schema bounds IDs, sizes and font values.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.content.output_html_rules import MAX_BYTES, MAX_OPS
from app.schemas.common import ErrorResponse
from app.schemas.workspace import DeckElementId as ElementId

OutputInlineText = Annotated[str, Field(max_length=MAX_BYTES)]
OutputOperationKind = Literal["set_text", "set_font", "insert_sibling", "delete_element", "insert_row", "delete_row"]


class OutputSetTextOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["set_text"]
    id: ElementId
    expected_text: OutputInlineText
    html: OutputInlineText


class OutputSetFontOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"minProperties": 3})

    kind: Literal["set_font"]
    id: ElementId
    family: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    size: Annotated[int, Field(strict=True, ge=10, le=96)] | None = None
    weight: Annotated[int, Field(strict=True, ge=100, le=900, multiple_of=100)] | None = None

    @model_validator(mode="after")
    def validate_font_fields(self) -> OutputSetFontOperation:
        if not self.model_fields_set.intersection({"family", "size", "weight"}):
            raise ValueError("at least one font field is required")
        return self


class OutputInsertSiblingOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["insert_sibling"]
    after_id: ElementId
    id: ElementId
    html: OutputInlineText


class OutputDeleteElementOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["delete_element"]
    id: ElementId


class OutputRowCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: ElementId
    html: OutputInlineText


class OutputInsertRowOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["insert_row"]
    after_id: ElementId
    id: ElementId
    # HTML caps colspan at 1000, so a table without spans has at most that many columns per row.
    cells: list[OutputRowCell] = Field(min_length=1, max_length=1000)


class OutputDeleteRowOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["delete_row"]
    id: ElementId


OutputOperation = Annotated[
    OutputSetTextOperation | OutputSetFontOperation | OutputInsertSiblingOperation | OutputDeleteElementOperation
    | OutputInsertRowOperation | OutputDeleteRowOperation,
    Field(discriminator="kind"),
]


class CandidateWorkspaceOutputTransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["output_transaction_v1"]
    base_revision_id: UUID
    ops: list[OutputOperation] = Field(min_length=1, max_length=MAX_OPS)
    client_save_id: UUID | None = None


class CandidateWorkspaceOutputRefusalResponse(ErrorResponse):
    """The first failing rule and its nullable location fields; `rule_detail` names the failing attribute or value."""

    error_code: Literal["output_html_invalid"]
    error_detail: str
    request_id: str
    rule: str
    element_id: ElementId | None
    op_kind: OutputOperationKind | None
    rule_detail: str | None
    hint: str | None
