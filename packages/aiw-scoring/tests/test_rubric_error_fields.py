"""RubricError carries its code and an engine-built location; its message is unchanged (item 16).

The messages were captured on main before the fields existed. apps/api maps the code and passes
the location (scoring_unit_checks), so neither reads the message text.
"""

import json

import pytest
from unit_fixture import BINDING, RUBRIC, package_binding, recovery_day_files, sha

from aiw_scoring.engine_score import effective_facts
from aiw_scoring.rubric import RubricError
from aiw_scoring.unit import compile_unit

SHEET = "rating/facts-sheet-v1-task1.json"
OVERLAY = "src/aiw_research/schemas/steps_v6/study1-facts-fields.json"
ENTRY_0 = "task_1:must_not_share[0]"


def protected(*entries, task=1):
    """Task 1 must_not_share entries in the facts sheet, with the binding repinned to it.

    ``task`` is the sheet's task value; the binding accepts any value equal to 1.
    """

    def edit(files):
        sheet = json.loads(files[SHEET])
        sheet["must_not_share"] = list(entries)
        files[SHEET] = json.dumps(sheet)
        binding = json.loads(files[BINDING])
        row = next(row for row in binding["facts"] if row["task"] == 1)
        row["approved"]["sha256"] = sha(files[SHEET])
        effective = effective_facts(sheet, package_binding().binding.overlay)
        row["effective_sha256"] = sha(json.dumps(effective, sort_keys=True))
        files[BINDING] = json.dumps(binding)
        if type(task) is not int:
            files[SHEET] = json.dumps(sheet | {"task": task})
            row["approved"]["sha256"] = sha(files[SHEET])
            row["effective_sha256"] = sha(json.dumps(effective | {"task": task}, sort_keys=True))
            files[BINDING] = json.dumps(binding)

    return edit


def rubric(**fields):
    def edit(files):
        files[RUBRIC] = json.dumps(json.loads(files[RUBRIC]) | fields)

    return edit


def overlay_pin(files):
    binding = json.loads(files[BINDING])
    binding["overlay"]["sha256"] = "0" * 64
    files[BINDING] = json.dumps(binding)


def sheet_pin(files):
    binding = json.loads(files[BINDING])
    binding["facts"][0]["approved"]["sha256"] = "0" * 64
    files[BINDING] = json.dumps(binding)


def spaced_extra_file(files):
    files["scenario/extra.json "] = "{}"


def large_binding(files):
    files[BINDING] = " " * 20_001


def located(code, suffix=""):
    """A must_not_share refusal: its message and its (code, location) pair."""
    return f"{code}:{ENTRY_0}{suffix}", code, f"{ENTRY_0}{suffix}"


ENTRY = dict(id="protected", markers=["TOKEN"])
LEVEL_RULE = json.loads(recovery_day_files()[RUBRIC])["level_rule"]
# A schema-valid change: the closed schema refuses any unknown key before the lock check.
LOCKED = LEVEL_RULE | {"weights": LEVEL_RULE["weights"] | {"hard": 4}}
SOURCE_IDS = located("invalid_must_not_share_source_ids", ".source_ids")
DELIVERABLES = "invalid_must_not_share_deliverables"
# name: (edit, message on main, code, location)
REFUSALS = {
    "entry_not_object": (protected("x"), *located("invalid_facts_must_not_share")),
    "entry_key": (protected(dict(ENTRY, colour=1)),
                  *located("invalid_must_not_share_key", ".colour")),
    "markers": (protected(dict(ENTRY, markers=[])),
                *located("invalid_must_not_share_markers", ".markers")),
    "source_ids_empty": (protected(dict(ENTRY, source_ids=[])), *SOURCE_IDS),
    "source_ids_unknown": (protected(dict(ENTRY, source_ids=["nope"])), *SOURCE_IDS),
    "deliverables_empty": (protected(dict(ENTRY, deliverables=[])),
                           *located(DELIVERABLES, ".deliverables")),
    "deliverables_type": (protected(dict(ENTRY, deliverables="plan")),
                          DELIVERABLES, DELIVERABLES, None),
    "package_pin": (overlay_pin, f"reference_hash_mismatch: {OVERLAY}",
                    "reference_hash_mismatch", OVERLAY),
    "unit_pin": (sheet_pin, f"reference_hash_mismatch: {SHEET}", "reference_hash_mismatch", SHEET),
    "locked": (rubric(level_rule=LOCKED), "unit_rubric_locked: level_rule",
               "unit_rubric_locked", "level_rule"),
    "binding_size": (large_binding, "binding_file_too_large", "binding_file_too_large", None),
    # The location is trimmed, and a must_not_share path outside task_[12]:must_not_share[i](.field)
    # gives none, as the operator detail of apps/api did before the location existed.
    "extra_file_space": (spaced_extra_file, "outside_pin_extra: scenario/extra.json ",
                         "outside_pin_extra", "scenario/extra.json"),
    "task_float": (protected(dict(ENTRY, markers=[]), task=1.0),
                   "invalid_must_not_share_markers:task_1.0:must_not_share[0].markers",
                   "invalid_must_not_share_markers", None),
    "empty_key": (protected(dict(ENTRY, **{"": 1})), f"invalid_must_not_share_key:{ENTRY_0}.",
                  "invalid_must_not_share_key", None),
}


@pytest.mark.parametrize("name", sorted(REFUSALS))
def test_each_refusal_keeps_its_message_and_carries_its_code_and_location(name):
    edit, message, code, location = REFUSALS[name]
    files = recovery_day_files()
    edit(files)
    with pytest.raises(RubricError) as caught:
        compile_unit(files, RUBRIC, BINDING)
    assert str(caught.value) == message
    assert (caught.value.code, caught.value.location) == (code, location)


def test_a_unit_without_its_binding_file_keeps_the_detail_out_of_the_location():
    with pytest.raises(RubricError) as caught:
        compile_unit(recovery_day_files(), RUBRIC, "scenario/missing.json")
    assert str(caught.value) == "unit_binding_missing: scenario/missing.json"
    assert (caught.value.code, caught.value.location) == ("unit_binding_missing", None)
