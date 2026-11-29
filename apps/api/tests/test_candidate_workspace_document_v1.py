from __future__ import annotations

from copy import deepcopy

import pytest

from app.schemas.documents import (
    CandidateWorkspaceDocumentError,
    document_content_hash,
    validate_document_v1,
)
from app.content.document_operations import (
    document_v1_to_markdown,
)
from app.content.document_compilation import (
    compile_document_v1,
)


def _document(*, text: str = "Plan 😀") -> dict:
    return {
        "schema_version": "document_v1",
        "presentation_type": "document",
        "presentation": {},
        "blocks": [
            {
                "block_id": "heading-1",
                "block_type": "heading",
                "text": "Working Session Plan",
                "attributes": {"level": 1},
                "marks": [],
            },
            {
                "block_id": "paragraph-1",
                "block_type": "paragraph",
                "text": text,
                "attributes": {},
                "marks": [{"type": "bold", "start_utf16": 0, "end_utf16": 4}],
            },
        ],
    }


def _email() -> dict:
    return {
        "schema_version": "document_v1",
        "presentation_type": "email",
        "presentation": {},
        "blocks": [
            {
                "block_id": "from",
                "block_type": "email_header",
                "text": "You <you@meridianhomesupply.com>",
                "attributes": {"field": "from"},
                "marks": [],
            },
            {
                "block_id": "to",
                "block_type": "email_header",
                "text": "Dana Whitfield <dana.whitfield@meridianhomesupply.com>",
                "attributes": {"field": "to"},
                "marks": [],
            },
            {
                "block_id": "cc",
                "block_type": "email_header",
                "text": "",
                "attributes": {"field": "cc"},
                "marks": [],
            },
            {
                "block_id": "bcc",
                "block_type": "email_header",
                "text": "",
                "attributes": {"field": "bcc"},
                "marks": [],
            },
            {
                "block_id": "subject",
                "block_type": "email_header",
                "text": "SwiftSeal Recovery Day",
                "attributes": {"field": "subject"},
                "marks": [],
            },
            {
                "block_id": "date",
                "block_type": "email_header",
                "text": "Draft",
                "attributes": {"field": "date"},
                "marks": [],
            },
            {
                "block_id": "body",
                "block_type": "paragraph",
                "text": "Hi Dana,\n\nHere is my recommendation.",
                "attributes": {},
                "marks": [],
            },
        ],
    }


def test_document_v1_validation_is_closed_and_hash_is_canonical() -> None:
    document = _document()
    reordered = {
        "blocks": document["blocks"],
        "presentation": {},
        "presentation_type": "document",
        "schema_version": "document_v1",
    }

    assert validate_document_v1(document) == document
    assert document_content_hash(document) == document_content_hash(reordered)

    with pytest.raises(CandidateWorkspaceDocumentError, match="document_invalid"):
        validate_document_v1({**document, "html": "<script>alert(1)</script>"})
    with pytest.raises(CandidateWorkspaceDocumentError, match="document_invalid"):
        validate_document_v1({**document, "schema_version": "document_v2"})


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document: document["blocks"].append(deepcopy(document["blocks"][0])),
        lambda document: document["blocks"][0].update({"block_type": "html"}),
        lambda document: document["blocks"][0]["attributes"].update({"onclick": "bad"}),
        lambda document: document["blocks"][1]["marks"].append(
            {"type": "underline", "start_utf16": 0, "end_utf16": 1}
        ),
        lambda document: document["blocks"][1]["marks"].append(
            {"type": "italic", "start_utf16": 5, "end_utf16": 6}
        ),
        lambda document: document["blocks"][1]["marks"].append(
            {"type": "bold", "start_utf16": 3, "end_utf16": 7}
        ),
    ],
)
def test_document_v1_rejects_duplicate_ids_types_attributes_and_invalid_utf16_marks(
    mutate,
) -> None:
    document = _document()
    mutate(document)

    with pytest.raises(CandidateWorkspaceDocumentError, match="document_invalid"):
        validate_document_v1(document)




















def _block_shapes(document: dict) -> list[tuple]:
    return [
        (block["block_type"], block["text"], block["attributes"], block["marks"])
        for block in document["blocks"]
    ]


@pytest.mark.parametrize(
    ("presentation_type", "source"),
    [
        (
            "document",
            "# Support decision memo\n\n"
            "Cases **A-12** and *B-7* need a manager.\nSecond line.\n\n"
            "## Next actions\n\n- Refund A-12\n- Escalate B-7\n\n"
            "1. Call the customer\n2. Log the refund\n\n---\n\nSigned off.",
        ),
        ("email", "From: Ops Lead\n\nTo: Finance\n\nSubject: Refund queue\n\nPlease approve **two** refunds."),
    ],
)
def test_document_v1_markdown_decompiles_to_the_markdown_it_compiles_from(
    presentation_type: str, source: str
) -> None:
    document = compile_document_v1(source, presentation_type=presentation_type, material_id="memo")

    markdown = document_v1_to_markdown(document)

    assert "block_id" not in markdown
    recompiled = compile_document_v1(markdown, presentation_type=presentation_type, material_id="memo")
    assert _block_shapes(recompiled) == _block_shapes(document)
