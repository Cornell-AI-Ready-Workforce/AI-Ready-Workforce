"""Pin report rendering from stored rows without replacing format logic."""

from unittest.mock import patch

import pytest

from app.services.employer_read_models import _report_deliverables
from format_characterization_helpers import (
    CASES, STAMP, artifact_input, assert_golden, encoded, observe, projection_bytes, session_input,
)


def project(artifact):
    session = session_input()
    with patch("app.services.employer_read_models._submitted_workspace_deliverable_rows",
               return_value=[(artifact, artifact["latest_revision"])]):
        return observe(lambda: [row.model_dump(mode="json") for row in _report_deliverables(session)])


@pytest.mark.parametrize("name", CASES)
def test_employer_bytes(name):
    assert_golden("employer", name, projection_bytes(name, project))


@pytest.mark.parametrize("name", ["document", "deck", "base64"])
def test_purge_marker_hides_retained_body_bytes(name):
    artifact = artifact_input(name)
    artifact["latest_revision"]["content_purged_at"] = STAMP
    assert_golden("employer", f"{name}_purge_marker", encoded(project(artifact)))


@pytest.mark.parametrize("artifact_type", ["ppt", "pptx", "slides_file", "slides"])
def test_employer_slide_type_bytes(artifact_type):
    artifact = artifact_input("base64")
    artifact.update(artifact_type=artifact_type, title="Deck.pptx")
    assert_golden("employer", artifact_type, encoded(project(artifact)))
