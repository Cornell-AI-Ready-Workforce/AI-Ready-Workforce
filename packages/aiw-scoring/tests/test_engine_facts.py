"""The effective facts writer (S10 Goal 1; facts-scope F5, F6, F7) on synthetic v2 sheets."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import traceback
from copy import deepcopy

import pytest
from binding_fixture import STUDY1_BINDING
from rubric_fixture import ROOT, pin_file

from aiw_scoring.engine_facts import (
    DROPPED,
    LEADING,
    TRAILING,
    build_effective_facts,
    effective_sha256,
    facts_file_bytes,
)
from aiw_scoring.engine_score import effective_facts
from aiw_scoring.step_prompts_v6 import BASELINE, FIELDS

STUDY1_MAP = {"calc_headcount": "headcount", "calc_all_in_cost": "cost_formula"}
OVERLAY = json.loads((BASELINE / "study1-facts-fields.json").read_bytes())
SCRIPT = ROOT / "scripts" / "engine_build_facts.py"
NAME = "private_synthetic_7731"


def v1(task):
    return json.loads(pin_file(f"rating/facts-sheet-v1-task{task}.json").read_bytes())


def v2(task):
    """The Study 1 sheet as a v2 sheet: its two scorer fields become calculations whose
    rule and tolerance join back to the v1 text."""
    sheet = v1(task)
    calculations = []
    for calc_id, field in STUDY1_MAP.items():
        rule, tolerance = str(sheet.pop(field)).rsplit(" ", 1)
        calculations.append(dict(id=calc_id, name=field, rule=rule, tolerance=tolerance))
    calculations.append(dict(id="calc_other", name="other", rule="Other.", tolerance="None."))
    return dict(
        sheet,
        built_from=[dict(role="reviewer_key", path="reviewer/facilitator_key.md")],
        deliverables=[dict(id="plan")],
        material_gap_items=[dict(item_id=gap) for gap in OVERLAY[str(task)]["material_gaps"]],
        minor_points=[dict(id="minor")],
        calculations=calculations,
    )


@pytest.mark.parametrize("task", [1, 2])
def test_a_v2_study1_sheet_gives_the_study1_effective_facts(task):
    built = build_effective_facts(v2(task), OVERLAY, STUDY1_MAP)
    legacy = effective_facts(v1(task), OVERLAY)
    assert list(built) == list(legacy)
    assert facts_file_bytes(built) == facts_file_bytes(legacy)
    rows = json.loads(STUDY1_BINDING.read_bytes())["facts"]
    assert effective_sha256(built) == rows[task - 1]["effective_sha256"]


def test_the_projection_keeps_v1_keys_overlay_and_mapped_fields_only():
    sheet = v2(1)
    built = build_effective_facts(sheet, OVERLAY, {"calc_other": "other_total"})
    assert list(built) == [*LEADING, "other_total", *TRAILING, *FIELDS]
    assert built["other_total"] == "Other. None."
    assert not set(DROPPED) & set(built) and "facilitator_key" not in json.dumps(built)
    built["sources"].append("changed")
    assert sheet == v2(1)


def no_key(name):
    return lambda sheet, overlay: sheet.pop(name)


def extra_key(sheet, overlay):
    sheet[NAME] = 1


def task_two(sheet, overlay):
    sheet["task"] = 2
    del overlay["2"]


def overlay_extra(sheet, overlay):
    overlay["1"][NAME] = []


def other_gap(sheet, overlay):
    sheet["material_gap_items"].append(dict(item_id=NAME))


def gaps_not_list(sheet, overlay):
    overlay["1"]["material_gaps"] = None


def gap_not_text(sheet, overlay):
    sheet["material_gap_items"] = [dict(item_id=1)]
    overlay["1"]["material_gaps"] = [1]


def calc_twice(sheet, overlay):
    sheet["calculations"].append(dict(sheet["calculations"][0], rule=NAME))


def rule(value):
    return lambda sheet, overlay: sheet["calculations"][0].update(rule=value)


def tolerance(value):
    return lambda sheet, overlay: sheet["calculations"][1].update(tolerance=value)


def gap_outside(sheet, overlay):
    sheet["material_gap_items"] = [dict(item_id=NAME)]
    overlay["1"]["material_gaps"] = [NAME]


REFUSALS = [
    (no_key("notes"), STUDY1_MAP, "facts_v2_keys_invalid"),
    (no_key("calculations"), STUDY1_MAP, "facts_v2_keys_invalid"),
    (extra_key, STUDY1_MAP, "facts_v2_keys_invalid"),
    (task_two, STUDY1_MAP, "facts_overlay_task_missing"),
    (overlay_extra, STUDY1_MAP, "facts_overlay_fields_invalid"),
    (other_gap, STUDY1_MAP, "facts_material_gaps_mismatch"),
    (gaps_not_list, STUDY1_MAP, "facts_material_gaps_mismatch"),
    (gap_not_text, STUDY1_MAP, "facts_material_gaps_mismatch"),
    (None, {NAME: "headcount"}, "facts_calculation_unknown"),
    (calc_twice, STUDY1_MAP, "facts_calculation_id_duplicate"),
    (rule(" "), STUDY1_MAP, "facts_calculation_text_invalid"),
    (tolerance(None), STUDY1_MAP, "facts_calculation_text_invalid"),
    (None, {"calc_headcount": "Head_count"}, "facts_calculation_field_invalid"),
    (None, {"calc_headcount": "headcount\n"}, "facts_calculation_field_invalid"),
    (None, {"calc_headcount": 7}, "facts_calculation_field_invalid"),
    (None, {"calc_headcount": "x", "calc_all_in_cost": "x"}, "facts_calculation_field_duplicate"),
    (None, {"calc_headcount": "notes"}, "facts_calculation_field_duplicate"),
    (None, {"calc_headcount": "built_from"}, "facts_calculation_field_duplicate"),
    (None, {"calc_headcount": "material_gaps"}, "facts_calculation_field_duplicate"),
    # validate_facts runs on the result.
    (gap_outside, STUDY1_MAP, "invalid_material_gaps"),
]


@pytest.mark.parametrize("edit,mapping,code", REFUSALS)
def test_refusals_are_fixed_codes(edit, mapping, code):
    sheet, overlay = v2(1), deepcopy(OVERLAY)
    if edit is not None:
        edit(sheet, overlay)
    with pytest.raises(ValueError) as raised:
        build_effective_facts(sheet, overlay, mapping)
    assert raised.value.args == (code,)
    assert NAME not in "".join(traceback.format_exception(raised.value))


@pytest.mark.parametrize("name", ["vendor_onboarding_day"])
def test_the_written_scenario_files_hold_the_projection(name):
    raw = pin_file(f"rating/{name}-facts-task1.json").read_bytes()
    facts = json.loads(raw)
    fields = ["headcount", "cost_formula"]
    assert list(facts) == [*LEADING, *fields, *TRAILING, *FIELDS]
    assert facts_file_bytes(facts) == raw
    # The judge reads this file: no reviewer-key path and no dropped v2 key at any depth.
    paths = ("facilitator_key", "reviewer_key.md", "reviewer/", "mint-manifests")
    assert not any(word in raw.decode() for word in (*paths, *(f'"{key}":' for key in DROPPED)))


def cli():
    spec = importlib.util.spec_from_file_location("engine_build_facts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inputs(tmp_path, sheet=None):
    paths = tmp_path / "sheet.json", tmp_path / "overlay.json"
    paths[0].write_text(json.dumps(sheet or v2(1)) if not isinstance(sheet, str) else sheet)
    paths[1].write_text(json.dumps(OVERLAY))
    return ["--sheet", str(paths[0]), "--overlay", str(paths[1])]


def test_the_cli_writes_the_file_and_prints_its_hashes(tmp_path):
    out = tmp_path / "facts.json"
    pairs = [arg for pair in STUDY1_MAP.items() for arg in ("--calculation", "=".join(pair))]
    argv = [*inputs(tmp_path), *pairs, "--out", str(out)]
    run = subprocess.run([sys.executable, SCRIPT, *argv], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    report = json.loads(run.stdout)
    assert out.read_bytes() == facts_file_bytes(effective_facts(v1(1), OVERLAY))
    assert (
        report["effective_sha256"]
        == json.loads(STUDY1_BINDING.read_bytes())["facts"][0]["effective_sha256"]
    )
    assert report["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()


DUPLICATE = f'{{"{NAME}": 1, "{NAME}": 2}}'
CLI_REFUSALS = [
    (None, ["calc_headcount=a", "calc_headcount=b"], "facts_calculation_id_duplicate"),
    (None, ["calc_headcount"], "facts_calculation_map_invalid"),
    (None, ["=headcount"], "facts_calculation_map_invalid"),
    (None, ["calc_headcount="], "facts_calculation_map_invalid"),
    (DUPLICATE, ["calc_headcount=headcount"], "facts_json_invalid"),
    ("{", ["calc_headcount=headcount"], "facts_json_invalid"),
    (None, [f"{NAME}=headcount"], "facts_calculation_unknown"),
]


@pytest.mark.parametrize("sheet,pairs,code", CLI_REFUSALS)
def test_the_cli_prints_a_fixed_refusal(tmp_path, capsys, sheet, pairs, code):
    out = tmp_path / "facts.json"
    argv = [*inputs(tmp_path, sheet), "--out", str(out)]
    argv += [arg for pair in pairs for arg in ("--calculation", pair)]
    assert cli().main(argv) == 1
    printed = capsys.readouterr().out
    assert json.loads(printed) == dict(refusal=code)
    assert NAME not in printed and not out.exists()


def test_the_cli_has_no_default_calculation_map(tmp_path, capsys):
    # L517: with no --calculation the file has no calculation fields, not the Study 1 ones.
    out = tmp_path / "facts.json"
    assert cli().main([*inputs(tmp_path), "--out", str(out)]) == 0
    written = json.loads(out.read_bytes())
    assert out.read_bytes() == facts_file_bytes(build_effective_facts(v2(1), OVERLAY, {}))
    assert not set(STUDY1_MAP.values()) & set(written) and "calculations" not in written
    assert json.loads(capsys.readouterr().out)["effective_sha256"] == effective_sha256(written)
