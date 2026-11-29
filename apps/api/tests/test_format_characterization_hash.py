"""Pin the persisted content identity, including Unicode JSON escaping."""

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from format_characterization_helpers import assert_golden, projection_bytes


def project(artifact):
    return workspace_content_hash(artifact["latest_revision"]["content"])


# Hashing sees JSON values, not formats. Keep Unicode text, a document and a plain object;
# projection_bytes also checks the None body of a purged revision for each.
@pytest.mark.parametrize("name", ["txt", "document", "json_object"])
def test_hash_bytes(name):
    assert_golden("hash", name, projection_bytes(name, project))
