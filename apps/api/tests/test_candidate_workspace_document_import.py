from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.schemas.documents import (
    CandidateWorkspaceDocumentError,
    validate_document_v1,
)
from app.content.document_compilation import (
    compile_email_draft_v1,
    compile_document_v1,
)


FIXTURE_DIR = Path(__file__).parent / "fixtures" / "document_v1"
ASSISTANT_FIXTURES = (
    ("assistant_email_draft", "email", "render-parity-assistant-email"),
    ("assistant_plan_draft", "document", "render-parity-assistant-plan"),
)
EMAIL_HEADERS = {
    "from": "Jordan Lee <jordan.lee@example.com>",
    "to": "Dana Whitfield <dana.whitfield@example.com>",
    "cc": "Elise Marchand <elise.marchand@example.com>",
    "bcc": "",
    "subject": "SwiftSeal recovery working session",
}
EMAIL_TEMPLATE = """From: Draft Sender <sender@example.com>

To: Draft Recipient <recipient@example.com>

Cc:

Bcc:

Subject: Draft

Date: Draft

Draft body.
"""


def _compile_assistant_fixture(
    stem: str,
    presentation_type: str,
    material_id: str,
) -> dict:
    markdown = (FIXTURE_DIR / f"{stem}.md").read_text()
    if presentation_type == "email":
        template = compile_document_v1(
            EMAIL_TEMPLATE,
            presentation_type="email",
            material_id=material_id,
        )
        return compile_email_draft_v1(
            markdown,
            header_values=EMAIL_HEADERS,
            existing_document=template,
            material_id=material_id,
        )
    return compile_document_v1(
        markdown,
        presentation_type=presentation_type,
        material_id=material_id,
    )


def test_compile_email_preserves_headers_body_and_inline_emphasis() -> None:
    content = """# MERIDIAN HOME SUPPLY CO.

**From:** Dana Whitfield <dana@example.com>

**To:** [You] <you@example.com>

**Sent:** Thursday, 10 September 2026, 07:52 PT

**Subject:** SwiftSeal West — need a working day next week

Hi —

Please own the logistics **end to end**.
"""

    document = compile_document_v1(
        content,
        presentation_type="email",
        material_id="attempt_1_request_md",
    )

    assert validate_document_v1(document) == document
    assert document["presentation_type"] == "email"
    assert [
        (block["attributes"]["field"], block["text"])
        for block in document["blocks"]
        if block["block_type"] == "email_header"
    ] == [
        ("from", "Dana Whitfield <dana@example.com>"),
        ("to", "[You] <you@example.com>"),
        ("date", "Thursday, 10 September 2026, 07:52 PT"),
        ("subject", "SwiftSeal West — need a working day next week"),
    ]
    emphasized = next(
        block for block in document["blocks"] if "end to end" in block["text"]
    )
    assert emphasized["text"] == "Please own the logistics end to end."
    assert emphasized["marks"] == [
        {"type": "bold", "start_utf16": 25, "end_utf16": 35}
    ]
    assert all("**" not in block["text"] for block in document["blocks"])


def test_compile_document_makes_markdown_structure_readable_and_editable() -> None:
    content = """# Working session plan

## Agenda

| Time | Session | Owner |
| --- | --- | --- |
| 08:30 | Welcome | Dana |
|  |  |  |

- Confirm attendance
1. Send the invite

---
"""

    document = compile_document_v1(
        content,
        presentation_type="document",
        material_id="working_session_plan",
    )

    assert validate_document_v1(document) == document
    assert [block["block_type"] for block in document["blocks"]] == [
        "heading",
        "heading",
        "paragraph",
        "paragraph",
        "paragraph",
        "list_item",
        "list_item",
        "divider",
    ]
    assert [block["text"] for block in document["blocks"]][2:5] == [
        "Time · Session · Owner",
        "08:30 · Welcome · Dana",
        "",
    ]
    assert document["blocks"][5]["attributes"] == {
        "list_type": "bullet",
        "level": 0,
    }
    assert document["blocks"][6]["attributes"] == {
        "list_type": "ordered",
        "level": 0,
    }


@pytest.mark.parametrize("presentation_type", ["pdf", "", None, "thread", "table"])
def test_compile_document_rejects_unknown_or_missing_presentation(
    presentation_type: str | None,
) -> None:
    code = "document_presentation_unsupported" if presentation_type in ("thread", "table") else "document_presentation_invalid"
    with pytest.raises(CandidateWorkspaceDocumentError, match=f"^{code}$"):
        compile_document_v1(
            "Readable content",
            presentation_type=presentation_type,
            material_id="source",
        )


def test_compile_document_ids_are_stable_and_material_scoped() -> None:
    first = compile_document_v1(
        "# Plan\n\nDraft it.",
        presentation_type="document",
        material_id="plan-a",
    )
    repeated = compile_document_v1(
        "# Plan\n\nDraft it.",
        presentation_type="document",
        material_id="plan-a",
    )
    other = compile_document_v1(
        "# Plan\n\nDraft it.",
        presentation_type="document",
        material_id="plan-b",
    )

    assert first == repeated
    assert [block["block_id"] for block in first["blocks"]] != [
        block["block_id"] for block in other["blocks"]
    ]


@pytest.mark.parametrize(
    ("stem", "presentation_type", "material_id"),
    ASSISTANT_FIXTURES,
)
def test_compile_assistant_draft_matches_pinned_fixture(
    stem: str,
    presentation_type: str,
    material_id: str,
) -> None:
    """Regenerate: PYTHONPATH=apps/api uv run python apps/api/tests/test_candidate_workspace_document_import.py"""
    expected = json.loads((FIXTURE_DIR / f"{stem}.json").read_text())

    assert _compile_assistant_fixture(stem, presentation_type, material_id) == expected


if __name__ == "__main__":
    for fixture in ASSISTANT_FIXTURES:
        stem = fixture[0]
        (FIXTURE_DIR / f"{stem}.json").write_text(
            json.dumps(_compile_assistant_fixture(*fixture), indent=2) + "\n"
        )
