"""Pin legacy display bytes and every highlight boundary in both directions."""

import json
from itertools import groupby, pairwise

import pytest

from app.services.submission_display import submission_display
from app.services.cowork_brief import render_cowork_submission
from format_characterization_helpers import (
    CASES, ROOT, assert_golden, encoded, observe, projection_bytes, selected,
)


def display_output(stored):
    display = submission_display(stored)
    forward = [display.to_raw(index) for index in range(len(display.text) + 1)]
    assert tuple(forward) == display.raw_offsets

    def runs(values):
        # Lossless delta runs keep complete boundary maps small, including identity maps.
        return {"start": values[0], "steps": [[step, len(list(group))] for step, group in
                groupby(right - left for left, right in pairwise(values))]}

    return {"text": display.text, "to_raw": runs(forward),
            "to_display": runs([display.to_display(index) for index in range(len(stored) + 1)])}


def legacy_stored(artifact):
    content = artifact["latest_revision"]["content"]
    body = content if isinstance(content, str) else json.dumps(content, indent=2, sort_keys=True, default=str)
    return f"## Deliverable: Output\n\n### Artifact: {artifact['title']}\n\n{body}"


def project(artifact):
    return {
        "legacy": display_output(legacy_stored(artifact)),
        "current": observe(lambda: display_output(render_cowork_submission([selected(artifact)]))),
    }


@pytest.mark.parametrize("name", CASES)
def test_display_bytes(name):
    assert_golden("display", name, projection_bytes(name, project))


def test_mixed_legacy_and_current_highlight_bytes():
    stored = (ROOT / "mixed_stored_submission.txt").read_bytes().decode("utf-8")
    assert_golden("display", "mixed", encoded(display_output(stored)))
