"""Pin changeset text previews before persistence."""

from copy import deepcopy

import pytest

from app.services.candidate_workspace_change_compilers import (
    _update_operation,
)
from format_characterization_helpers import artifact_input, assert_golden, case_input, encoded, observe


def changed_content(name):
    content = deepcopy(case_input(name)["content"])
    if isinstance(content, str):
        return content.replace("中 evidence<br>Second line", "Changed 中") if name in {"deck", "invalid_deck"} else content + "\nChanged 中"
    content["blocks"][0]["text"] += " Changed 中"
    return content


@pytest.mark.parametrize("name", ["txt", "deck", "invalid_deck"])
@pytest.mark.parametrize("envelope", ["metadata", "no_metadata"])
def test_update_preview_bytes(name, envelope):
    artifact = artifact_input(name, envelope)
    revision = artifact["latest_revision"]
    actual = observe(lambda: _update_operation(
        artifact, path=artifact["title"], base_revision_id=revision["revision_id"],
        before=revision["content"], after=changed_content(name), metadata=revision.get("metadata") or {},
        no_op_code="artifact_content_unchanged",
    ))
    assert_golden("previews", f"{name}-{envelope}", encoded(actual))






def test_preview_truncation_bytes():
    artifact = artifact_input("txt")
    # One exact-limit string and one over-limit string pin the real 20,000-character boundary.
    before = "中😀e\u0301" * 5000
    actual = _update_operation(artifact, path=artifact["title"], base_revision_id=artifact["latest_revision_id"],
                               before=before, after=before + "界", metadata={}, no_op_code="unchanged")
    assert_golden("previews", "truncation", encoded({key: actual[key] for key in ("before_preview", "after_preview")}))
