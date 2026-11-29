"""The Recovery Day one-shot holds the same unit bytes that test_unit_parity exercises."""

import json
import re
from pathlib import Path

from unit_fixture import BINDING, RUBRIC, recovery_day_files

ONE_SHOT = (Path(__file__).resolve().parents[3]
            / "apps/api/tests/fixtures/reviewed_one_shots/recovery-day-unit.sql")


def one_shot_unit():
    # read_bytes, not read_text: newline translation would change the literal.
    [literal] = re.findall(r"\$unit\$(.*?)\$unit\$", ONE_SHOT.read_bytes().decode("utf-8"), re.S)
    return json.loads(literal)


def test_the_one_shot_files_are_the_package_bytes():
    unit = one_shot_unit()
    keys = (unit["version_label"], unit["rubric"], unit["binding"])
    assert keys == ("recovery_day_v1", RUBRIC, BINDING)
    assert unit["files"] == recovery_day_files()
