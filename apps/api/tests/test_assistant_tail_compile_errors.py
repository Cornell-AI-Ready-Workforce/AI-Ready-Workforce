import pytest

from app.services.ai_assistant_tools import changeset_compile_error_result


FIX_TEXTS = {
    "write_file_no_op": "The write call changed nothing: the content is the same as the current file. If the file already does what the user asked, say so in your reply. Otherwise send the changed content.",
    "stale_base_revision": "The {tool} call did not apply: the revision you sent is not the file's current revision. Use the current revision of the file from Current file reads or a new read, then send the {tool} call again.",
    "base_revision_id_invalid": "The {tool} call did not apply: base_revision_id must be a revision id with text. Send the revision id of the file from Current file reads or your latest read.",
}


@pytest.mark.parametrize("code,text", FIX_TEXTS.items())
@pytest.mark.parametrize("tool", ["write"])
def test_compile_error_uses_exact_owner_text(code, text, tool):
    assert changeset_compile_error_result(tool_name=tool, error_code=code, error_detail="ignored") == {
        "ok": False, "error_code": code, "message": text.format(tool=tool),
    }


# Unmapped codes share one generic message; tool and detail formatting share one path.
@pytest.mark.parametrize("detail,tool,code", [
    (None, "write", "unknown_code"),
    ("invalid value", "edit", "unknown_code"),
])
def test_unmapped_compile_error_keeps_generic_message(detail, tool, code):
    assert changeset_compile_error_result(tool_name=tool, error_code=code, error_detail=detail) == {
        "ok": False, "error_code": code,
        "message": f"Correct the {tool} call for {code}.{' ' + detail if detail else ''} Then retry the {tool} call.",
    }
