"""Pin Moves text and its block-text compiler projection independently."""

import pytest

from app.services.candidate_workspace_change_compilers import _document_text
from app.services.session_evidence import bounded_evidence, document_text, evidence_text
from app.services.session_segments import document_revisions
from app.projections.stream import StreamSlice
from format_characterization_helpers import CASES, assert_golden, observe, projection_bytes


def project(artifact):
    revision = artifact["latest_revision"]
    content = revision["content"]
    return {
        "text": observe(lambda: evidence_text(content, metadata=revision.get("metadata"))),
        "document_text": observe(lambda: document_text(content, metadata=revision.get("metadata"))),
        "session_segments": observe(lambda: document_revisions(
            StreamSlice(artifact["session_id"], artifact["tenant_id"], [], [], [revision], [], []),
            [{"visible_revision_ids": [revision["revision_id"]]}],
        )),
        "block_text": _document_text(content)
        if isinstance(content, dict) and isinstance(content.get("blocks"), list) else None,
        "bounded": observe(lambda: bounded_evidence(
            [], [], [revision], [], task_prompt="", final_response="", items=[],
        )),
    }


@pytest.mark.parametrize("name", CASES)
def test_evidence_bytes(name):
    assert_golden("evidence", name, projection_bytes(name, project))
