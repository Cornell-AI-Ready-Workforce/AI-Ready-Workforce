"""Pin stored workspace bodies at the submission rendering boundary."""

import pytest

from app.services.cowork_brief import render_cowork_submission
from format_characterization_helpers import (
    CASES, artifact_input, assert_golden, observe, projection_bytes, selected,
)


def project(artifact):
    return observe(lambda: render_cowork_submission([selected(artifact)]))


@pytest.mark.parametrize("name", CASES)
def test_submission_bytes(name):
    assert_golden("submission", name, projection_bytes(name, project))


def test_multiple_deliverable_bytes():
    from format_characterization_helpers import ROOT, encoded
    import json

    names = json.loads((ROOT / "submission_order.json").read_bytes())
    actual = render_cowork_submission([selected(artifact_input(name)) for name in names])
    assert_golden("submission", "multiple", encoded(actual))
