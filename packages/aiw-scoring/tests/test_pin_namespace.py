"""The pin namespace of the scoring package (L525): package pins and rating/ pins only."""

import pytest

from aiw_scoring.rubric import RubricError, _package_directory, _package_root, _read


def test_package_and_rating_pins_read_package_files():
    root = _package_root()
    package = _package_directory()
    rubric = "src/aiw_research/schemas/rubrics/study1-draft13.json"
    sheet = "rating/facts-sheet-v1-task1.json"
    assert _read(root, rubric) == (package / "schemas/rubrics/study1-draft13.json").read_bytes()
    assert _read(root, sheet) == (package / "rating/facts-sheet-v1-task1.json").read_bytes()
    assert root.used == {sheet}


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("docs/unknown.json", "outside_pin_missing"),
        ("rating/unknown.json", "outside_pin_missing"),
        ("src/aiw_scoring/schemas/rubrics/study1-draft13.json", "outside_pin_missing"),
        ("src/aiw_research/schemas/rubrics/unknown.json", "unresolved_file"),
    ],
)
def test_an_unknown_pin_is_refused(name, code):
    with pytest.raises(RubricError, match=f"^{code}: {name}$"):
        _read(_package_root(), name)
